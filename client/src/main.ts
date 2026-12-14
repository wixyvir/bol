import "./style.css";
import { Game } from "./game/game";
import { Hud } from "./ui/hud";
import { joinScreen, landingScreen, messageScreen } from "./ui/screens";

const app = document.querySelector<HTMLDivElement>("#app")!;
const ROOM_PATH = /^\/r\/([a-z0-9]{4,16})\/?$/;

function show(screen: HTMLElement): void {
  app.replaceChildren(screen);
}

async function createRoom(): Promise<void> {
  const resp = await fetch("/api/rooms", { method: "POST" });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const { path } = (await resp.json()) as { path: string };
  history.pushState(null, "", path);
  await route();
}

async function enterRoom(roomId: string): Promise<void> {
  const resp = await fetch(`/api/rooms/${roomId}`);
  if (resp.status === 404) {
    show(messageScreen("Room not found", "This link has expired or is wrong.", { label: "Create a new room", href: "/" }));
    return;
  }
  const status = (await resp.json()) as { humans: number; max_humans: number };
  if (status.humans >= status.max_humans) {
    show(messageScreen("Room full", `This room already has ${status.max_humans} players.`, { label: "Create a new room", href: "/" }));
    return;
  }
  show(
    joinScreen(roomId, (name) => {
      const hud = new Hud(roomId);
      const stage = document.createElement("div");
      stage.className = "stage";
      app.replaceChildren(stage, hud.root);
      new Game(stage, hud).start(roomId, name).catch((e: unknown) => {
        console.error(e);
        show(messageScreen("Something went wrong", String(e), { label: "Retry", href: location.pathname }));
      });
    }),
  );
}

async function route(): Promise<void> {
  const match = ROOM_PATH.exec(location.pathname);
  if (match?.[1]) await enterRoom(match[1]);
  else show(landingScreen(createRoom));
}

window.addEventListener("popstate", () => void route());
void route();
