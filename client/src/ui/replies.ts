import type { ChatMsg } from "../protocol";
import { el } from "./dom";

/** Offers disappear by themselves: by then the bot has gone on with its life. */
const OFFER_MS = 60_000;

/** Replies to the bot that last talked to us. Click one or press its number; typing works too. */
export class SuggestedReplies {
  readonly root = el("div", { className: "replies", attrs: { hidden: "" } });
  private offer: { to: string; texts: string[] } | undefined;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor(private readonly onSay: (text: string, to: string) => void) {}

  show(msg: ChatMsg): void {
    this.clear();
    this.offer = { to: msg.speaker_id, texts: msg.suggestions };
    this.root.replaceChildren(
      el("p", { text: `Reply to ${msg.speaker_name}` }),
      ...msg.suggestions.map((text, i) => {
        const button = el("button", { attrs: { type: "button" } }, [el("kbd", { text: String(i + 1) }), text]);
        button.addEventListener("click", () => this.pick(i));
        return button;
      }),
    );
    this.root.hidden = false;
    this.timer = setTimeout(() => this.clear(), OFFER_MS);
  }

  pick(index: number): void {
    const text = this.offer?.texts[index];
    if (this.offer === undefined || text === undefined) return;
    this.onSay(text, this.offer.to);
    this.clear(); // at once, so a double click does not say it twice
  }

  speakerLeft(playerId: string): void {
    if (this.offer?.to === playerId) this.clear();
  }

  clear(): void {
    clearTimeout(this.timer);
    this.offer = undefined;
    this.root.hidden = true;
    this.root.replaceChildren(); // removing a focused button also gives the keyboard back
  }
}
