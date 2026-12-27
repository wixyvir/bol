import type { ChatMsg } from "../protocol";
import { el } from "./dom";

const MAX_LINES = 50;

/** Chat log and input. Enter opens it (see Controls), Enter sends, Esc cancels. */
export class ChatBox {
  readonly root: HTMLElement;
  private readonly log = el("ol", { className: "chat-log", attrs: { "aria-live": "polite" } });
  private readonly input = el("input", {
    attrs: { maxlength: "200", autocomplete: "off", placeholder: "Enter to talk to people nearby", "aria-label": "Chat" },
  });

  /** ``onDone`` runs when the player is finished typing; ``sent`` is false when they cancelled. */
  constructor(onSay: (text: string) => void, onDone: (sent: boolean) => void) {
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

  private close(): void {
    this.input.value = "";
    this.input.blur();
  }
}
