import { expect, test } from "@playwright/test";
import { botsPort } from "../playwright.config";
import { Player } from "./helpers";

test.use({ baseURL: `http://127.0.0.1:${botsPort}` });

test("bots join the round, wander about and answer a player", async ({ browser, request }, testInfo) => {
  test.setTimeout(120_000);
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const ana = await Player.join(browser, path, "Ana");
  await expect(ana.page.locator(".players li")).toHaveCount(1);
  await ana.page.getByRole("button", { name: "Start the round" }).click();
  await expect(ana.page.locator(".players .tag.bot")).toHaveCount(3);

  const bots = ana.messages.flatMap((m) => (m.type === "player_joined" ? [m.player] : []));
  expect(bots.map((b) => b.kind)).toEqual(["bot", "bot", "bot"]);
  await expect.poll(() => bots.every((b) => ana.whereIs(b.id))).toBe(true);
  const before = bots.map((b) => ana.whereIs(b.id));
  await expect
    .poll(() => bots.filter((b, i) => String(ana.whereIs(b.id)) !== String(before[i])).length, { timeout: 30_000 })
    .toBe(3);

  const bot = bots[0]!;
  await ana.page.keyboard.press("Enter");
  await ana.page.keyboard.type(`${bot.name}, where is the lantern?`);
  await ana.page.keyboard.press("Enter");
  await expect(ana.page.locator(".chat-log")).toContainText(
    `${bot.name} → Ana You ask me about “${bot.name}, where is the lantern?”`,
  );

  // It suggests replies: pick one by number while playing, or click it.
  const replies = ana.page.locator(".replies button");
  await expect(replies).toHaveText(["1You know more than that.", "2Never mind.", "3Who might know?"]);
  await ana.page.screenshot({ path: testInfo.outputPath("replies.png") });
  await ana.page.keyboard.press("Digit3");
  await expect(ana.page.locator(".chat-log")).toContainText(`Ana → ${bot.name} Who might know?`);
  await expect(ana.page.locator(".chat-log")).toContainText("You ask me about “Who might know?”");
  await replies.filter({ hasText: "Never mind." }).click();
  await expect(ana.page.locator(".chat-log")).toContainText(`Ana → ${bot.name} Never mind.`);

  // While the chat box is open, nobody talks over the player.
  await expect(ana.page.locator(".chat-log")).toContainText("You ask me about “Never mind.”");
  await ana.page.keyboard.press("Enter");
  await ana.page.waitForTimeout(500); // whatever was on its way has arrived
  const heard = ana.messages.filter((m) => m.type === "chat").length;
  for (const word of ["let ", "me ", "think"]) {
    await ana.page.keyboard.type(word);
    await ana.page.waitForTimeout(3000);
  }
  expect(ana.messages.filter((m) => m.type === "chat")).toHaveLength(heard);
  await ana.page.keyboard.press("Escape");

  // The debug overlay, on for this server only, shows what every bot is up to.
  await expect(ana.page.locator(".debug section")).toHaveCount(3);
  await expect(ana.page.locator(".debug")).toContainText("secret");
  await ana.walkTo(ana.whereIs(bot.id)!, 4);
  await ana.page.screenshot({ path: testInfo.outputPath("bots.png") });
});
