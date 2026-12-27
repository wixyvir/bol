import type { BotDebugMsg } from "../protocol";
import { el } from "./dom";

/** What each bot hides, plans and thinks. Stays hidden unless the server runs with BOL_BOT_DEBUG. */
export class BotDebugPanel {
  readonly root = el("div", { className: "card debug", attrs: { hidden: "" } });
  private readonly bots = new Map<string, HTMLElement>();

  update(msg: BotDebugMsg): void {
    this.root.hidden = false;
    const seconds = msg.latency_s.toFixed(1);
    const rows: [string, string][] = [
      ["secret", msg.secret],
      ["plan", msg.plan],
      ["thought", msg.thought],
      ["did", msg.actions],
      ["why", msg.trigger && `${msg.trigger}, ${seconds} s`],
    ];
    const section = el("section", {}, [
      el("h2", { text: msg.name + (msg.thinking ? " (thinking…)" : "") }),
      el("dl", {}, rows.filter(([, v]) => v).flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })])),
    ]);
    const old = this.bots.get(msg.bot_id);
    if (old) old.replaceWith(section);
    else this.root.append(section);
    this.bots.set(msg.bot_id, section);
  }

  remove(botId: string): void {
    this.bots.get(botId)?.remove();
    this.bots.delete(botId);
    this.root.hidden = this.bots.size === 0;
  }
}
