import { expect, test, type Browser, type Page } from "@playwright/test";
import { Player } from "./helpers";

/** Open a fresh browser context (a separate player) and join the room at `url`. */
async function join(browser: Browser, url: string, name: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await page.goto(url);
  await page.getByPlaceholder("Your name").fill(name);
  await page.getByRole("button", { name: "Join" }).click();
  await expect(page.locator(".status")).toHaveText("connected");
  return page;
}

async function playerNames(page: Page): Promise<string[]> {
  return page.locator(".players li").evaluateAll((els) => els.map((el) => el.firstChild?.textContent ?? ""));
}

test("two players join by link, see each other, and leaving frees the slot", async ({ browser }) => {
  const host = await (await browser.newContext()).newPage();
  await host.goto("/");
  await host.getByRole("button", { name: "Create a room" }).click();
  await expect(host).toHaveURL(/\/r\/[a-z0-9]{10}$/);
  const roomUrl = host.url();
  await host.getByPlaceholder("Your name").fill("Ana");
  await host.getByRole("button", { name: "Join" }).click();
  await expect(host.locator(".status")).toHaveText("connected");

  const guest = await join(browser, roomUrl, "Ben");
  await expect.poll(() => playerNames(host)).toEqual(["Ana", "Ben"]);
  await expect.poll(() => playerNames(guest)).toEqual(["Ben", "Ana"]);
  await expect(guest.locator(".nametag", { hasText: "Ana" })).toBeVisible();

  // Ana walks forward; the move must be accepted by the server (no correction logged).
  const corrections: string[] = [];
  host.on("console", (m) => m.text().includes("corrected") && corrections.push(m.text()));
  await host.keyboard.down("KeyW");
  await host.waitForTimeout(800);
  await host.keyboard.up("KeyW");
  expect(corrections).toEqual([]);

  // Going back closes Ben's connection (review HC02): Ana sees him leave and becomes alone.
  await guest.goBack();
  await expect.poll(() => playerNames(host)).toEqual(["Ana"]);
  const status = await (await host.request.get(roomUrl.replace("/r/", "/api/rooms/"))).json();
  expect(status.humans).toBe(1);
});

test("a name tag cannot be read through a wall", async ({ browser, request }) => {
  test.setTimeout(180_000);
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const ana = await Player.join(browser, path, "Ana");
  const ben = await Player.join(browser, path, "Ben");
  const tag = ben.page.locator(".nametag", { hasText: "Ana" });
  await ana.walkTo([-16.2, -14.5], 0.5); // in the cabin; she opens the door on her way
  await ben.walkTo([-16.2, -9.5], 0.5); // in front of it
  await expect(tag).toBeVisible();
  await ben.walkTo([-20.5, -10.5], 0.5); // round the corner, no further away
  await expect(tag).toBeHidden();
  await ben.walkTo([-16.2, -9.5], 0.5);
  await expect(tag).toBeVisible();
  await ben.walkToFixture("fix_cabin_door", 1.8); // a step further he may stand in the doorway
  await expect(ben.page.locator(".prompt")).toContainText("E: close the cabin door");
  await ben.page.keyboard.press("KeyE");
  await expect.poll(() => ben.status("fix_cabin_door")).toBe("closed");
  await expect(tag).toBeHidden();
});

test("a page and a server of different versions say so", async ({ page, request }) => {
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const crashes: Error[] = [];
  page.on("pageerror", (error) => crashes.push(error));
  // A server from before there were doors.
  const old = (json: string) => JSON.stringify({ ...JSON.parse(json), fixtures: undefined });
  await page.route(/\/scene\.json/, async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, body: old(await response.text()) });
  });
  await page.routeWebSocket(/\/ws\//, (ws) => {
    const server = ws.connectToServer();
    server.onMessage((m) => ws.send(old(String(m)).replace(/"protocol_version":\d+/, '"protocol_version":6')));
  });
  await page.goto(path);
  await page.getByPlaceholder("Your name").fill("Ana");
  await page.getByRole("button", { name: "Join" }).click();
  await expect(page.getByText("not the same version")).toBeVisible();
  expect(crashes).toEqual([]);
});

test("an unknown room shows a single clear screen", async ({ page }) => {
  await page.goto("/r/zzzzzzzzzz");
  await expect(page.getByRole("heading", { name: "Room not found" })).toHaveCount(1);
});
