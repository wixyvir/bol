import { expect, test, type Browser, type Page } from "@playwright/test";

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

test("an unknown room shows a single clear screen", async ({ page }) => {
  await page.goto("/r/zzzzzzzzzz");
  await expect(page.getByRole("heading", { name: "Room not found" })).toHaveCount(1);
});
