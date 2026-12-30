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

  // While they type, nobody talks over the player. An open chat box alone does not count.
  await expect(ana.page.locator(".chat-log")).toContainText("You ask me about “Never mind.”");
  const typing = () => ana.sent.flatMap((m) => (m.type === "typing" ? [m.active] : []));
  const quiet = typing().length;
  await ana.page.keyboard.press("Enter");
  await expect(ana.page.getByLabel("Chat")).toBeFocused();
  await ana.page.waitForTimeout(1000);
  expect(typing()).toHaveLength(quiet);
  await ana.page.keyboard.type("well, ");
  await expect.poll(() => typing().at(-1)).toBe(true);
  await ana.page.waitForTimeout(500); // whatever was on its way has arrived
  const heard = ana.messages.filter((m) => m.type === "chat").length;
  for (const word of ["let ", "me ", "think"]) {
    await ana.page.keyboard.type(word);
    await ana.page.waitForTimeout(3000);
  }
  expect(ana.messages.filter((m) => m.type === "chat")).toHaveLength(heard);
  await expect.poll(() => typing().at(-1), { timeout: 8000 }).toBe(false); // a pause, still focused
  await expect(ana.page.getByLabel("Chat")).toBeFocused();
  await ana.page.keyboard.press("Escape");

  // The debug overlay, on for this server only, shows what every bot is up to.
  await expect(ana.page.locator(".debug section")).toHaveCount(3);
  await expect(ana.page.locator(".debug")).toContainText("secret");
  await ana.walkTo(ana.whereIs(bot.id)!, 4);
  await ana.page.screenshot({ path: testInfo.outputPath("bots.png") });
});

test("every line has a bubble on screen, wherever its speaker is", async ({ browser, request }, testInfo) => {
  test.setTimeout(90_000);
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const { page, messages } = await Player.join(browser, path, "Ana");
  await page.getByRole("button", { name: "Start the round" }).click();
  await expect(page.locator(".players .tag.bot")).toHaveCount(3);
  const bots = messages.flatMap((m) => (m.type === "player_joined" ? [m.player.name] : []));

  const ask = async (name: string) => {
    await page.keyboard.press("Enter");
    await page.keyboard.type(`${name}, hello?`);
    await page.keyboard.press("Enter");
  };
  const bubble = (name: string) => page.locator(`.bubble[data-who="${name}"]:visible`);
  for (const name of bots) {
    await ask(name);
    await expect(bubble(name)).toContainText(`“${name}, hello?”`);
  }
  await page.screenshot({ path: testInfo.outputPath("bubbles.png") });
  const boxes = await page.evaluate(() =>
    [...document.querySelectorAll(".bubble:not([hidden]), .hud .card, .replies:not([hidden])")].map((e) => {
      const { left, top, right, bottom } = e.getBoundingClientRect();
      return { bubble: e.className.startsWith("bubble"), left, top, right, bottom };
    }),
  );
  const bubbles = boxes.filter((b) => b.bubble);
  expect(bubbles.length).toBeGreaterThanOrEqual(bots.length);
  for (const b of bubbles) {
    expect(b.left >= 0 && b.top >= 0 && b.right <= 960 && b.bottom <= 600).toBe(true);
    const over = boxes.filter(
      (o) => o !== b && o.left < b.right && b.left < o.right && o.top < b.bottom && b.top < o.bottom,
    );
    expect(over).toEqual([]);
  }

  // Asked again, a bot thinks without taking back what it said.
  const last = bots.at(-1)!;
  await ask(last);
  await expect(page.locator(`.bubble.thinking[data-who="${last}"]`)).toContainText("You ask me about");
});

test("the host sets the scene: language, context, mood, ten bots", async ({ browser }, testInfo) => {
  test.setTimeout(120_000);
  const context = "Un village de pêcheurs, au lendemain de la tempête. Tout le monde est à cran.";
  const lobby = await (await browser.newContext({ locale: "fr-FR" })).newPage();
  await lobby.goto("/");
  await expect(lobby.getByLabel("Language of the characters")).toHaveValue("fr"); // from the browser
  await lobby.getByLabel("Context").fill(context);
  await lobby.screenshot({ path: testInfo.outputPath("create.png") });
  await lobby.getByRole("button", { name: "Create a room" }).click();
  await expect(lobby.locator(".panel .context")).toHaveText(context);
  await expect(lobby.locator(".panel")).toContainText("Français");
  const path = new URL(lobby.url()).pathname;

  const ana = await Player.join(browser, path, "Ana");
  const ben = await Player.join(browser, path, "Ben");
  await expect(ben.page.locator(".room .context")).toHaveText(context);
  await expect(ben.page.locator(".settings > p")).toHaveText("3 AI bots · mood: any");
  await expect(ben.page.locator(".settings .chip:visible")).toHaveCount(0);

  await ana.page.getByRole("button", { name: "scary" }).click();
  await ana.page.getByRole("button", { name: "absurd" }).click();
  await ana.page.getByLabel("AI bots").fill("10");
  await ana.page.getByText("Your own characters").click();
  await ana.page.getByLabel("Character ideas").fill("un pirate qui a peur de l'eau");
  await ana.page.screenshot({ path: testInfo.outputPath("settings.png") });
  await ana.page.getByRole("button", { name: "Start the round" }).click();
  await expect(ben.page.locator(".card.round")).toContainText("inventing this round's characters");
  const last = ben.messages.filter((m) => m.type === "settings").at(-1);
  expect(last).toMatchObject({ tones: ["scary", "absurd"], bot_count: 10, characters: [] });

  // Clicking Start also saved what was being typed. Ana's browser may lag behind Ben's.
  await expect
    .poll(() => ana.messages.flatMap((m) => (m.type === "settings" ? [m.characters] : [])).at(-1))
    .toEqual(["un pirate qui a peur de l'eau"]);

  await expect(ana.page.locator(".players .tag.bot")).toHaveCount(10);
  await expect(ana.page.locator(".timer")).toBeVisible();
  await expect(ana.page.locator(".goal")).toContainText("Votre objectif secret");
  const names = ana.messages.flatMap((m) => (m.type === "player_joined" ? [m.player.name] : []));
  expect(new Set(names).size).toBe(11); // Ben and ten different characters
  await expect.poll(() => ana.messages.some((m) => m.type === "chat"), { timeout: 30_000 }).toBe(true);
  await ana.page.screenshot({ path: testInfo.outputPath("ten-bots.png") });
});

test("late answers from the server do not undo what the host picks next", async ({ page, request }) => {
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const answers: (() => void)[] = []; // held back until we let them through
  await page.routeWebSocket(/\/ws\//, (ws) => {
    const server = ws.connectToServer();
    server.onMessage((message) => {
      const late = String(message).includes('"type":"settings"') && !String(message).includes('"tones":[]');
      if (late) answers.push(() => ws.send(message));
      else ws.send(message);
    });
  });
  await page.goto(path);
  await page.getByPlaceholder("Your name").fill("Ana");
  await page.getByRole("button", { name: "Join" }).click();
  await page.getByRole("button", { name: "fun" }).click();
  await page.getByRole("button", { name: "scary" }).click();
  await expect.poll(() => answers.length).toBe(2);
  answers[0]!(); // it only knows about "fun"
  await page.waitForTimeout(200);
  await page.getByRole("button", { name: "absurd" }).click();
  await expect.poll(() => answers.length).toBe(3);
  answers.slice(1).forEach((letThrough) => letThrough());
  await expect(page.locator('.chip[aria-pressed="true"]')).toHaveText(["fun", "scary", "absurd"]);
});
