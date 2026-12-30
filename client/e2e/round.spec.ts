import { expect, test } from "@playwright/test";
import { Player } from "./helpers";

test("two players play a full round: chat, goals, podium, play again", async ({ browser, request }, testInfo) => {
  test.setTimeout(180_000);
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const ana = await Player.join(browser, path, "Ana");
  const ben = await Player.join(browser, path, "Ben");

  // Only the host can start.
  await expect(ben.page.locator(".card.round")).toContainText("Waiting for the host");
  await ana.page.getByRole("button", { name: "Start the round" }).click();
  for (const { page } of [ana, ben]) {
    await expect(page.locator(".timer")).toHaveText(/^(10:00|9:5\d)$/);
    await expect(page.locator(".goal")).toContainText("Your secret goal: find");
  }
  expect(await ana.page.locator(".goal").innerText()).not.toBe(await ben.page.locator(".goal").innerText());

  // Proximity chat: Enter, type (game keys included), Enter. Ben is next to Ana at the start.
  await ana.page.keyboard.press("Enter");
  await ana.page.keyboard.type("hey Ben, <b>feet</b> first");
  await ana.page.keyboard.press("Enter");
  await expect(ben.page.locator(".chat-log")).toContainText("Ana hey Ben, <b>feet</b> first");
  await expect(ben.page.locator(".bubble:visible")).toHaveText("hey Ben, <b>feet</b> first");
  await ben.page.screenshot({ path: testInfo.outputPath("playing.png") });

  await ana.completeGoal();
  await expect(ana.page.locator(".goal")).toContainText("Found:");
  await expect(ben.page.locator(".toasts")).toContainText("Ana finished 1st!");

  // Ana walks far away: Ben must not hear her any more. Not onto the key, which may be his goal.
  await ana.walkTo([-11, -6.5], 1);
  await ana.page.keyboard.press("Enter");
  await ana.page.keyboard.type("found mine");
  await ana.page.keyboard.press("Enter");
  await expect(ana.page.locator(".chat-log")).toContainText("found mine");

  // Refreshing mid-round, even as the last one searching, keeps the round and the goal.
  const benGoal = await ben.page.locator(".goal").innerText();
  await ben.reload();
  await expect(ben.page.locator(".goal")).toHaveText(benGoal);
  await expect(ana.page.locator(".players li")).toHaveText([/^Ana/, /^Ben(?! 2)/]);

  // Ana is typing with the mouse captured when the round ends: the podium needs the mouse.
  await ana.page.locator("canvas").click({ position: { x: 480, y: 300 } });
  await expect.poll(() => ana.page.evaluate(() => document.pointerLockElement?.tagName)).toBe("CANVAS");
  await ana.page.keyboard.press("Enter");
  await ana.page.keyboard.type("nearly there?");

  await ben.completeGoal();
  expect(ben.messages.filter((m) => m.type === "chat")).toHaveLength(1);
  for (const { page } of [ana, ben]) {
    const podium = page.getByRole("dialog", { name: "Podium" });
    await expect(podium).toContainText("Everyone found their goal.");
    await expect(podium.locator(".winners li")).toHaveText([/^1stAnafound /, /^2ndBenfound /]);
  }
  await ana.page.keyboard.press("Enter");
  await ana.page.waitForTimeout(300);
  expect(await ana.page.evaluate(() => document.pointerLockElement)).toBeNull();
  await ana.page.screenshot({ path: testInfo.outputPath("podium.png") });

  // The podium can be put aside and opened again.
  await ana.page.getByRole("button", { name: "Look around" }).click();
  await expect(ana.page.getByRole("dialog")).toHaveCount(0);
  await ana.page.getByRole("button", { name: "Show podium" }).click();

  await ana.page.getByRole("dialog").getByRole("button", { name: "Play again" }).click();
  await expect(ben.page.getByRole("dialog")).toHaveCount(0);
  await expect(ben.page.locator(".goal")).toContainText("Your secret goal: find");
});

test("objects are picked up, seen in someone else's hands, and handed over", async ({ browser, request }) => {
  test.setTimeout(120_000);
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const ana = await Player.join(browser, path, "Ana");
  const ben = await Player.join(browser, path, "Ben");
  await ana.walkTo([11, 11], 1.2);
  await expect(ana.page.locator(".prompt")).toHaveText("E: pick up a red leather book");
  await ana.page.keyboard.press("KeyE");
  await expect(ana.page.locator(".prompt")).toContainText("F: drop a red leather book");
  await ben.walkTo(ana.position(), 1.2);
  await expect(ana.page.locator(".prompt")).toContainText("E: give a red leather book to Ben");
  await ana.page.keyboard.press("KeyE");
  await expect(ben.page.locator(".toasts")).toContainText("Ana gave you a red leather book.");
  await expect(ben.page.locator(".prompt")).toContainText("F: drop a red leather book");
  await ben.page.keyboard.press("KeyF");
  await expect(ben.page.locator(".prompt")).not.toContainText("F: drop");
});
