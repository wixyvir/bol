import type { PlayerInfo } from "../protocol";
import { el } from "./dom";
import { messageScreen } from "./screens";

/** In-game overlay: invite link, player list, connection status and controls help. */
export class Hud {
  readonly root: HTMLElement;
  private readonly players = el("ul", { className: "players" });
  private readonly status = el("span", { className: "status", text: "connecting…" });
  private fatalShown = false;

  constructor(roomId: string) {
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
    });
    this.root = el("div", { className: "hud" }, [
      el("div", { className: "card room" }, [
        el("div", {}, [el("strong", { text: `Room ${roomId}` }), " ", this.status]),
        copy,
        this.players,
      ]),
      el("div", {
        className: "card help",
        text: "WASD to move · click to look around · Esc to free the mouse · wheel to zoom",
      }),
    ]);
  }

  setStatus(status: "connected" | "disconnected"): void {
    this.status.textContent = status;
    this.status.dataset.state = status;
  }

  setPlayers(players: PlayerInfo[], selfId: string): void {
    this.players.replaceChildren(
      ...players.map((p) => {
        const li = el("li", { text: p.name });
        if (p.id === selfId) li.append(el("span", { className: "tag", text: "you" }));
        if (p.is_host) li.append(el("span", { className: "tag", text: "host" }));
        if (p.kind === "bot") li.append(el("span", { className: "tag bot", text: "bot" }));
        return li;
      }),
    );
  }

  /** Show the disconnect screen. Only the first call counts, so it never stacks up. */
  showFatal(text: string): void {
    if (this.fatalShown) return;
    this.fatalShown = true;
    this.root.append(messageScreen("Disconnected", text, { label: "Rejoin", href: location.pathname }));
  }
}

async function copyText(text: string): Promise<void> {
  if (!navigator.clipboard?.writeText) throw new Error("clipboard unavailable");
  await navigator.clipboard.writeText(text);
}
