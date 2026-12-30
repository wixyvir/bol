import { expect, test, type Page } from "@playwright/test";
import { botsPort } from "../playwright.config";
import { Player } from "./helpers";

const withVoice = `http://127.0.0.1:${botsPort}`;

/** Adds up how many seconds of sound the page starts to play. */
async function countSound(page: Page): Promise<() => Promise<number>> {
  await page.evaluate(() => {
    const start = AudioBufferSourceNode.prototype.start;
    (window as unknown as { heard: number }).heard = 0;
    AudioBufferSourceNode.prototype.start = function (...args) {
      const loud = this.buffer!.getChannelData(0).some((v) => Math.abs(v) > 0.1);
      if (loud) (window as unknown as { heard: number }).heard += this.buffer!.duration;
      return start.apply(this, args);
    };
  });
  return () => page.evaluate(() => (window as unknown as { heard: number }).heard);
}

test("each player chooses whether to hear bots and whether to talk", async ({ browser, request }, testInfo) => {
  test.setTimeout(120_000);
  const { path } = (await (await request.post(`${withVoice}/api/rooms`)).json()) as { path: string };
  const ana = await Player.join(browser, withVoice + path, "Ana");
  const ben = await Player.join(browser, withVoice + path, "Ben");
  const speeches: string[] = [];
  for (const { page } of [ana, ben]) {
    page.on("request", (r) => r.url().includes("/api/speech/") && speeches.push(page === ana.page ? "Ana" : "Ben"));
  }
  await ana.page.getByRole("button", { name: "Start the round" }).click();
  await expect(ana.page.locator(".players .tag.bot")).toHaveCount(3);
  const bot = ana.messages.flatMap((m) => (m.type === "player_joined" && m.player.kind === "bot" ? [m.player] : []))[0]!;
  const log = (player: Player) => player.page.locator(".chat-log");

  // Off until somebody turns it on: typing and reading, as ever.
  const hear = ana.page.getByRole("button", { name: "Hear bots" });
  const talk = ana.page.getByRole("button", { name: "Talk" });
  await expect(hear).toHaveAttribute("aria-pressed", "false");
  await expect(talk).toHaveAttribute("aria-pressed", "false");
  await ana.page.keyboard.press("KeyV");
  await expect(ana.page.locator(".toasts")).toContainText("Turn on “Talk”");
  await ana.page.keyboard.press("Enter");
  await ana.page.keyboard.type(`${bot.name}, hello?`);
  await ana.page.keyboard.press("Enter");
  await expect(log(ana)).toContainText(`You ask me about “${bot.name}, hello?”`);
  expect(speeches).toEqual([]);

  // Ana listens; Ben goes on reading.
  await hear.click();
  await expect(hear).toHaveText("Hear bots: on");
  const heard = await countSound(ana.page);
  const line = `${bot.name}, what do you sound like?`;
  await ana.page.keyboard.press("Enter");
  await ana.page.keyboard.type(line);
  await ana.page.keyboard.press("Enter");
  await expect(log(ana)).toContainText(`You ask me about “${line}”`, { timeout: 30_000 });
  await expect.poll(heard).toBeGreaterThan(3);
  expect(speeches).not.toContain("Ben");
  expect(ben.messages.some((m) => m.type === "chat" && m.speech_id !== null)).toBe(false);

  // Ana talks: her words are a chat message like any other, for Ben too.
  await talk.click();
  await expect(talk).toHaveText("Talk: hold V");
  await ana.page.waitForTimeout(500);
  expect(ana.audioFrames).toBe(0); // an open microphone sends nothing by itself
  await ana.page.keyboard.down("KeyV");
  await expect(ana.page.locator(".caption")).toHaveText("I can hear you");
  await ana.page.waitForTimeout(1500);
  await ana.page.screenshot({ path: testInfo.outputPath("voice.png") });
  await ana.page.keyboard.up("KeyV");
  await expect(log(ana)).toContainText(/Ana I can hear you, for [23] seconds\./);
  await expect(log(ben)).toContainText(/Ana I can hear you, for [23] seconds\./);
  await expect(ana.page.locator(".caption")).toBeHidden();
  const sent = ana.audioFrames;
  await ana.page.waitForTimeout(500);
  expect(ana.audioFrames).toBe(sent);

  // The choice survives a refresh, and both can be turned off again.
  await ana.reload();
  await expect(hear).toHaveText("Hear bots: on");
  await expect(talk).toHaveText("Talk: hold V");
  await hear.click();
  await talk.click();
  await expect(hear).toHaveText("Hear bots: off");
  await expect(talk).toHaveText("Talk: off");
  await expect.poll(() => ana.sent.filter((m) => m.type === "listen").at(-1)).toMatchObject({ active: false });
});

test("without permission for the microphone, the player is told and types on", async ({ browser, request }) => {
  const { path } = (await (await request.post(`${withVoice}/api/rooms`)).json()) as { path: string };
  const { page } = await Player.join(browser, withVoice + path, "Ana");
  await page.evaluate(() => {
    const refuse = () => Promise.reject(new DOMException("Permission denied", "NotAllowedError"));
    navigator.mediaDevices.getUserMedia = refuse;
  });
  await page.getByRole("button", { name: "Talk" }).click();
  await expect(page.locator(".toasts")).toContainText("blocks the microphone");
  await expect(page.getByRole("button", { name: "Talk" })).toHaveText("Talk: off");
  await page.keyboard.press("Enter");
  await page.keyboard.type("Still here");
  await page.keyboard.press("Enter");
  await expect(page.locator(".chat-log")).toContainText("Ana Still here");
});

test("a server without a voice key offers no voice", async ({ browser, request }) => {
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const { page } = await Player.join(browser, path, "Ana");
  await expect(page.locator(".chat input")).toBeVisible();
  await expect(page.locator(".voice")).toBeHidden();
});
