import { expect, test, type Page } from "@playwright/test";
import { botsPort } from "../playwright.config";
import { Player } from "./helpers";

const withVoice = `http://127.0.0.1:${botsPort}`;

interface Ears {
  /** Seconds of sound the page started to play. */
  heard: number;
  /** Where the last line comes from. */
  from: PannerNode | undefined;
}

/** Listens to what the page plays. */
async function countSound(page: Page): Promise<() => Promise<{ heard: number; from: [number, number] | undefined }>> {
  await page.evaluate(() => {
    const start = AudioBufferSourceNode.prototype.start;
    const ears = ((window as unknown as { ears: Ears }).ears = { heard: 0, from: undefined });
    const Panner = window.PannerNode;
    window.PannerNode = class extends Panner {
      constructor(...args: ConstructorParameters<typeof Panner>) {
        super(...args);
        (ears as Ears).from = this;
      }
    };
    AudioBufferSourceNode.prototype.start = function (...args) {
      const loud = this.buffer!.getChannelData(0).some((v) => Math.abs(v) > 0.1);
      if (loud) ears.heard += this.buffer!.duration;
      return start.apply(this, args);
    };
  });
  return () =>
    page.evaluate(() => {
      const { heard, from } = (window as unknown as { ears: Ears }).ears;
      return { heard, from: from && [from.positionX.value, from.positionZ.value] };
    });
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
  await expect.poll(async () => (await heard()).heard).toBeGreaterThan(3);
  // From where the bot stands, wherever it went.
  const { from } = await heard();
  const stands = ana.whereIs(bot.id)!;
  expect(Math.hypot(from![0] - stands[0], from![1] - stands[1])).toBeLessThan(2);
  expect(Math.hypot(...from!)).toBeGreaterThan(0);
  expect(speeches).not.toContain("Ben");
  expect(ben.messages.some((m) => m.type === "chat" && m.speech_id !== null)).toBe(false);

  // While the browser keeps the page silent, lines are skipped: later, they would play all at once.
  await ana.page.evaluate(() =>
    Object.defineProperty(AudioContext.prototype, "state", { configurable: true, get: () => "suspended" }),
  );
  const fetched = speeches.length;
  const unheard = `${bot.name}, one more thing?`;
  await ana.page.keyboard.press("Enter");
  await ana.page.keyboard.type(unheard);
  await ana.page.keyboard.press("Enter");
  await expect(log(ana)).toContainText(`You ask me about “${unheard}”`, { timeout: 30_000 });
  expect(speeches.length).toBe(fetched);

  // Ana talks: her words are a chat message like any other, for Ben too.
  await talk.click();
  await expect(talk).toHaveText("Talk: hold V");
  await ana.page.waitForTimeout(500);
  expect(ana.audioFrames).toBe(0); // an open microphone sends nothing by itself
  await ana.page.keyboard.down("KeyV");
  const pressed = Date.now();
  await expect(ana.page.locator(".caption")).toHaveText("I can hear you");
  await ana.page.waitForTimeout(1500);
  await ana.page.screenshot({ path: testInfo.outputPath("voice.png") });
  await ana.page.keyboard.up("KeyV");
  // All that was said, however long the screenshot took: the first word and the last.
  const spoken = (Date.now() - pressed) / 1000;
  const words = /Ana I can hear you, for (\d+) seconds\./;
  await expect(log(ana)).toContainText(words);
  await expect(log(ben)).toContainText(words);
  expect(Math.abs(Number(words.exec((await log(ana).textContent()) ?? "")?.[1]) - spoken)).toBeLessThan(1.5);
  await expect(ana.page.locator(".caption")).toBeHidden();
  const sent = ana.audioFrames;
  await ana.page.waitForTimeout(500);
  expect(ana.audioFrames).toBe(sent);

  // Another microphone does not reuse the numbers of the last one's sentences.
  await talk.click();
  await talk.click();
  await expect(talk).toHaveText("Talk: hold V");
  await ana.page.keyboard.press("KeyV", { delay: 600 });
  const starts = () => ana.sent.flatMap((m) => (m.type === "talk" && m.action === "start" ? [m.talk_id] : []));
  await expect.poll(starts).toEqual([1, 2]);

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

test("over plain HTTP on a network, players hear and type but cannot talk", async ({ browser, request }) => {
  const { path } = (await (await request.post(`${withVoice}/api/rooms`)).json()) as { path: string };
  const { page } = await Player.join(browser, `http://bol.test:${botsPort}${path}`, "Ana");
  expect(await page.evaluate(() => window.isSecureContext)).toBe(false);
  await page.getByRole("button", { name: "Talk" }).click();
  await expect(page.locator(".toasts")).toContainText("only allows the microphone on HTTPS pages");
  await expect(page.getByRole("button", { name: "Talk" })).toHaveText("Talk: off");
  await page.getByRole("button", { name: "Hear bots" }).click();
  await expect(page.getByRole("button", { name: "Hear bots" })).toHaveText("Hear bots: on");
  await page.keyboard.press("Enter");
  await page.keyboard.type("Still here");
  await page.keyboard.press("Enter");
  await expect(page.locator(".chat-log")).toContainText("Ana Still here");
});

test("a microphone that cannot be used is let go", async ({ browser, request }) => {
  const { path } = (await (await request.post(`${withVoice}/api/rooms`)).json()) as { path: string };
  const { page } = await Player.join(browser, withVoice + path, "Ana");
  await page.evaluate(() => {
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async (wanted) => {
      const stream = await open(wanted);
      (window as unknown as { mic: MediaStream }).mic = stream;
      return stream;
    };
    window.AudioContext = class {
      constructor() {
        throw new DOMException("too many", "NotSupportedError");
      }
    } as unknown as typeof AudioContext;
  });
  await page.getByRole("button", { name: "Talk" }).click();
  await expect(page.locator(".toasts")).toContainText("You can still type");
  const states = () =>
    page.evaluate(() => (window as unknown as { mic: MediaStream }).mic.getTracks().map((t) => t.readyState));
  expect(await states()).toEqual(["ended"]);
});

test("a server without a voice key offers no voice", async ({ browser, request }) => {
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const { page } = await Player.join(browser, path, "Ana");
  await expect(page.locator(".chat input")).toBeVisible();
  await expect(page.locator(".voice")).toBeHidden();
});
