import type { SettingsMsg } from "../protocol";
import { el } from "./dom";
import { characterIdeas, MAX_TONES, TONES, type Tone } from "./texts";

export type RoundSettings = Pick<SettingsMsg, "tones" | "bot_count" | "characters">;

/**
 * Mood, number of bots and character ideas for the next round. The host edits them, everyone
 * else reads them.
 */
export class SettingsPanel {
  readonly root = el("div", { className: "settings", attrs: { hidden: "" } });
  private readonly summary = el("p");
  private readonly form = el("div", { className: "settings-form" });
  private readonly chips = new Map<Tone, HTMLButtonElement>();
  private readonly count = el("input", { attrs: { type: "range", min: "0", step: "1", "aria-label": "AI bots" } });
  private readonly countText = el("strong");
  private readonly ideas = el("textarea", {
    attrs: { rows: "3", "aria-label": "Character ideas", placeholder: "a pirate who is afraid of water\na very polite thief" },
  });
  private tones: Tone[] = [];
  private msg: SettingsMsg | undefined;
  private isHost = false;
  /** Whether the form holds the server's settings. From then on only this host changes them, so
   * the form is right and the server's answers, which may be late, are not copied into it. */
  private loaded = false;

  constructor(private readonly onChange: (settings: RoundSettings) => void) {
    for (const tone of TONES) {
      const chip = el("button", { className: "chip", text: tone, attrs: { type: "button", "aria-pressed": "false" } });
      chip.addEventListener("click", () => {
        chip.blur(); // give the keyboard back to the game
        this.tones = this.tones.includes(tone) ? this.tones.filter((t) => t !== tone) : [...this.tones, tone];
        this.showTones(); // at once: a second click must build on the first
        this.send();
      });
      this.chips.set(tone, chip);
    }
    this.count.addEventListener("input", () => this.showCount());
    this.count.addEventListener("change", () => {
      this.count.blur();
      this.send();
    });
    this.ideas.addEventListener("change", () => this.send());
    this.form.append(
      el("div", { className: "field" }, [
        el("span", { text: `Mood (up to ${MAX_TONES})` }),
        el("div", { className: "chips" }, [...this.chips.values()]),
      ]),
      el("label", { className: "field" }, [el("span", {}, ["AI bots: ", this.countText]), this.count]),
      el("details", {}, [
        el("summary", { text: "Your own characters (optional)" }),
        el("p", { text: "One idea per line. The AI builds on them and invents the others." }),
        this.ideas,
      ]),
    );
    this.root.append(this.form, this.summary);
  }

  update(msg: SettingsMsg): void {
    this.msg = msg;
    this.render();
  }

  setHost(isHost: boolean): void {
    this.isHost = isHost;
    this.loaded = false;
    this.render();
  }

  private render(): void {
    const msg = this.msg;
    this.root.hidden = msg === undefined;
    if (!msg) return;
    this.form.hidden = !this.isHost || msg.max_bots === 0;
    this.summary.hidden = !this.form.hidden;
    this.summary.textContent =
      msg.max_bots === 0
        ? "This server has no AI bots."
        : `${msg.bot_count} AI ${msg.bot_count === 1 ? "bot" : "bots"} · mood: ${msg.tones.join(", ") || "any"}`;
    if (!this.isHost || this.loaded) return;
    this.loaded = true;
    this.tones = [...msg.tones];
    this.showTones();
    this.count.max = String(msg.max_bots);
    this.count.value = String(msg.bot_count);
    this.showCount();
    this.ideas.value = msg.characters.join("\n");
  }

  private showTones(): void {
    for (const [tone, chip] of this.chips) {
      const on = this.tones.includes(tone);
      chip.setAttribute("aria-pressed", String(on));
      chip.disabled = !on && this.tones.length >= MAX_TONES;
    }
  }

  private showCount(): void {
    this.countText.textContent = this.count.value;
  }

  private send(): void {
    this.onChange({
      tones: this.tones,
      bot_count: Number(this.count.value),
      characters: characterIdeas(this.ideas.value, this.msg?.max_bots ?? 0),
    });
  }
}
