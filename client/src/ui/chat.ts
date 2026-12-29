import type { ChatMsg } from "../protocol";
import { el } from "./dom";

const MAX_LINES = 50;
/** The server forgets that we are typing after 6 s, so it is told again well before that. */
const TYPING_EVERY_MS = 3000;
/** A pause this long between two keys is no longer typing: bots may speak again. */
const TYPING_PAUSE_MS = 5000;

export interface ChatHandlers {
  onSay(text: string): void;
  /** Keeps bots waiting while the player writes. */
  onTyping(active: boolean): void;
  /** The player is finished; ``sent`` is false when they cancelled. */
  onDone(sent: boolean): void;
}

/** Chat log and input. Enter opens it (see Controls), Enter sends, Esc cancels. */
export class ChatBox {
  readonly root: HTMLElement;
  private readonly log = el("ol", { className: "chat-log", attrs: { "aria-live": "polite" } });
  private readonly input = el("input", {
    attrs: { maxlength: "200", autocomplete: "off", placeholder: "Enter to talk to people nearby", "aria-label": "Chat" },
  });

  /** Set while the player is typing, which takes more than an open chat box. */
  private repeat: ReturnType<typeof setInterval> | undefined;
  private pause: ReturnType<typeof setTimeout> | undefined;

  constructor(private readonly handlers: ChatHandlers) {
    const { onSay, onDone } = handlers;
    const form = el("form", {}, [this.input]);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const text = this.input.value.trim();
      if (text) onSay(text);
      this.close();
      onDone(true);
    });
    this.input.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      this.close();
      onDone(false);
    });
    this.input.addEventListener("input", () => this.typed());
    this.input.addEventListener("blur", () => this.stopTyping());
    this.root = el("div", { className: "card chat" }, [this.log, form]);
  }

  open(): void {
    this.input.focus();
  }

  add(msg: ChatMsg, selfId: string, addressee: string | undefined): void {
    const who = msg.speaker_name + (addressee ? ` → ${addressee}` : "");
    this.log.append(
      el("li", { className: msg.speaker_id === selfId ? "self" : "" }, [
        el("strong", { text: who }),
        ` ${msg.text}`,
      ]),
    );
    while (this.log.childElementCount > MAX_LINES) this.log.firstElementChild?.remove();
    this.log.scrollTop = this.log.scrollHeight;
  }

  private typed(): void {
    if (!this.input.value.trim()) return this.stopTyping(); // erased: there is nothing to wait for
    clearTimeout(this.pause);
    this.pause = setTimeout(() => this.stopTyping(), TYPING_PAUSE_MS);
    if (this.repeat !== undefined) return;
    this.handlers.onTyping(true);
    this.repeat = setInterval(() => this.handlers.onTyping(true), TYPING_EVERY_MS);
  }

  private stopTyping(): void {
    clearTimeout(this.pause);
    if (this.repeat === undefined) return;
    clearInterval(this.repeat);
    this.repeat = undefined;
    this.handlers.onTyping(false);
  }

  private close(): void {
    this.input.value = "";
    this.input.blur();
  }
}
