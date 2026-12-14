import type { PlayerInfo } from "../protocol";
import { el } from "./dom";
import { messageScreen } from "./screens";

/** In-game overlay: invite link, player list, connection status and controls help. */
export class Hud {
  readonly root: HTMLElement;
  private readonly players = el("ul", { className: "players" });
  private readonly status = el("span", { className: "status", text: "connecting…" });

  constructor(roomId: string) {
    const copy = el("button", { text: "Copy invite link", attrs: { type: "button" } });
    copy.addEventListener("click", () => {
      void navigator.clipboard.writeText(location.href).then(() => {
        copy.textContent = "Link copied";
        setTimeout(() => (copy.textContent = "Copy invite link"), 1500);
      });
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

  showFatal(text: string): void {
    this.root.append(messageScreen("Disconnected", text, { label: "Rejoin", href: location.pathname }));
  }
}
