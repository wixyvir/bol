import "./style.css";
import { Game } from "./game/game";
import { resumeToken } from "./net/resume";
import { NavigationGuard, parseRoute } from "./router";
import { joinScreen, landingScreen, messageScreen, type NewRoom, WrongPasswordError } from "./ui/screens";

const app = document.querySelector<HTMLDivElement>("#app")!;
const nav = new NavigationGuard();
let game: Game | undefined;

function show(screen: HTMLElement): void {
  app.replaceChildren(screen);
}

/** Leave the current room, if any: closes its socket so the server frees the slot at once. */
function leaveGame(): void {
  game?.dispose();
  game = undefined;
}

async function createRoom(room: NewRoom, password: string): Promise<void> {
  const resp = await fetch("/api/rooms", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...room, password }),
  });
  if (resp.status === 403) throw new WrongPasswordError();
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const { path } = (await resp.json()) as { path: string };
  history.pushState(null, "", path);
  await route();
}

async function enterLanding(token: number): Promise<void> {
  const resp = await fetch("/api/config");
  if (!resp.ok) throw new Error(`the server answered HTTP ${resp.status}`);
  const config = (await resp.json()) as { needs_password: boolean };
  if (nav.isCurrent(token)) show(landingScreen(config.needs_password, createRoom));
}

async function enterRoom(roomId: string, token: number): Promise<void> {
  const resp = await fetch(`/api/rooms/${roomId}`);
  if (!nav.isCurrent(token)) return;
  if (resp.status === 404) {
    show(messageScreen("Room not found", "This link has expired or is wrong.", { label: "Create a new room", href: "/" }));
    return;
  }
  if (!resp.ok) throw new Error(`the server answered HTTP ${resp.status}`);
  const status = (await resp.json()) as { humans: number; max_humans: number } & NewRoom;
  if (!nav.isCurrent(token)) return;
  // After a refresh the server may still count our own old connection: let it decide.
  if (status.humans >= status.max_humans && !resumeToken(roomId)) {
    show(messageScreen("Room full", `This room already has ${status.max_humans} players.`, { label: "Create a new room", href: "/" }));
    return;
  }
  show(
    joinScreen(roomId, status, (name) => {
      if (!nav.isCurrent(token)) return;
      const stage = document.createElement("div");
      stage.className = "stage";
      app.replaceChildren(stage);
      game = new Game(stage, roomId, status.language);
      app.append(game.hud.root);
      game.start(name).catch((e: unknown) => {
        if (!nav.isCurrent(token)) return;
        leaveGame();
        showError(e);
      });
    }),
  );
}

function showError(e: unknown): void {
  console.error(e);
  show(messageScreen("Something went wrong", String(e), { label: "Retry", href: location.pathname }));
}

async function route(): Promise<void> {
  const token = nav.begin();
  leaveGame();
  const target = parseRoute(location.pathname);
  try {
    if (target.kind === "room") await enterRoom(target.roomId, token);
    else await enterLanding(token);
  } catch (e) {
    if (nav.isCurrent(token)) showError(e);
  }
}

window.addEventListener("popstate", () => void route());
window.addEventListener("pagehide", leaveGame);
void route();
