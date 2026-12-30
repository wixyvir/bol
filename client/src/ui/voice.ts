import type { VoiceFeature } from "../voice/choice";
import { el } from "./dom";

const LABELS: Record<VoiceFeature, { off: string; on: string; title: string }> = {
  listen: { off: "Hear bots: off", on: "Hear bots: on", title: "Bots speak out loud. Their text always shows too." },
  talk: { off: "Talk: off", on: "Talk: hold V", title: "Hold V and speak instead of typing. Nothing is sent otherwise." },
};

/** Two switches under the chat, and what the player is saying while they talk. */
export class VoicePanel {
  readonly root = el("div", { className: "voice", attrs: { hidden: "" } });
  onToggle: (feature: VoiceFeature, on: boolean) => void = () => {};
  private readonly words = el("p", { className: "caption", attrs: { hidden: "", "aria-live": "polite" } });
  private readonly switches: Record<VoiceFeature, HTMLButtonElement>;
  private said = "";

  constructor() {
    this.switches = { listen: this.makeSwitch("listen"), talk: this.makeSwitch("talk") };
    this.root.append(this.words, el("div", { className: "chips" }, [this.switches.listen, this.switches.talk]));
  }

  offer(canListen: boolean, canTalk: boolean): void {
    this.switches.listen.hidden = !canListen;
    this.switches.talk.hidden = !canTalk;
    this.root.hidden = !canListen && !canTalk;
  }

  set(feature: VoiceFeature, on: boolean): void {
    const button = this.switches[feature];
    button.setAttribute("aria-pressed", String(on));
    button.textContent = LABELS[feature][on ? "on" : "off"];
    if (feature === "talk" && !on) this.caption(null);
  }

  /** The words so far; null once there is nothing to show. */
  caption(text: string | null): void {
    this.said = text ?? "";
    this.words.hidden = text === null;
    this.words.textContent = this.said || "Listening…";
  }

  /** The player is done; the last words are on their way. */
  writing(): void {
    this.words.textContent = `${this.said} …`.trim();
  }

  private makeSwitch(feature: VoiceFeature): HTMLButtonElement {
    const { off, title } = LABELS[feature];
    const button = el("button", { className: "chip", text: off, attrs: { type: "button", "aria-pressed": "false", title } });
    button.addEventListener("click", () => {
      button.blur(); // give the keyboard back to the game
      this.onToggle(feature, button.getAttribute("aria-pressed") !== "true");
    });
    return button;
  }
}
