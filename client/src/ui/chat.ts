import type { ChatMsg } from "../protocol";
import { el } from "./dom";

const MAX_LINES = 50;
/** The server forgets that we are typing after 6 s, so it is told again well before that. */
const TYPING_EVERY_MS = 3000;
/** An open chat box nobody types in stops counting as typing after this long. */
const TYPING_IDLE_MS = 20_000;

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

  private typingTimer: ReturnType<typeof setInterval> | undefined;
  private lastInput = 0;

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
    this.input.addEventListener("focus", () => this.startTyping());
    this.input.addEventListener("blur", () => this.stopTyping());
    this.input.addEventListener("input", () => {
      this.lastInput = Date.now();
      if (this.typingTimer === undefined) this.startTyping();
    });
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

  private startTyping(): void {
    this.lastInput = Date.now();
    clearInterval(this.typingTimer);
    this.handlers.onTyping(true);
    this.typingTimer = setInterval(() => {
      // The box may also have been taken off the page, which does not always blur it.
      if (document.activeElement !== this.input || Date.now() - this.lastInput > TYPING_IDLE_MS) this.stopTyping();
      else this.handlers.onTyping(true);
    }, TYPING_EVERY_MS);
  }

  private stopTyping(): void {
    if (this.typingTimer === undefined) return;
    clearInterval(this.typingTimer);
    this.typingTimer = undefined;
    this.handlers.onTyping(false);
  }

  private close(): void {
    this.input.value = "";
    this.input.blur();
  }
}
