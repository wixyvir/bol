import { expect, test } from "@playwright/test";
import { isEasy, luckyRoom, luckyRound, nameOf, Player } from "./helpers";

test("two players play a full round: chat, goals, podium, play again", async ({ browser, request, baseURL }, testInfo) => {
  test.setTimeout(300_000);
  // Both have something to find that takes no searching.
  const seats = await luckyRound(request, baseURL!, ["Ana", "Ben"], (dealt) => dealt.every(isEasy));
  const [ana, ben] = [await Player.takeOver(browser, seats[0]!), await Player.takeOver(browser, seats[1]!)];
  for (const { page } of [ana, ben]) {
    await expect(page.locator(".timer")).toHaveText(/^(10:00|[89]:\d\d)$/);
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

  // Ana walks far away: Ben must not hear her any more. The bridge is nobody's goal.
  await ana.walkTo([23.5, 0], 1);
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
  await expect(ben.page.locator(".goal")).toContainText("Your secret goal:");
});

test("objects are picked up, seen in someone else's hands, and handed over", async ({ browser, request }) => {
  test.setTimeout(240_000);
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const ana = await Player.join(browser, path, "Ana");
  const ben = await Player.join(browser, path, "Ben");
  // Only the host can start.
  await expect(ana.page.getByRole("button", { name: "Start the round" })).toBeVisible();
  await expect(ben.page.locator(".card.round")).toContainText("Waiting for the host");
  const id = ana.knownObjects()[0]!;
  const book = nameOf(id);
  await ana.walkTo(ana.objectAt(id), 1);
  await expect(ana.page.locator(".prompt")).toHaveText(`E: pick up ${book}`);
  await ana.page.keyboard.press("KeyE");
  await expect(ana.page.locator(".prompt")).toContainText(`F: drop ${book}`);
  await ben.walkTo(ana.position(), 1.2);
  await expect(ana.page.locator(".prompt")).toContainText(`E: give ${book} to Ben`);
  await ana.page.keyboard.press("KeyE");
  await expect(ben.page.locator(".toasts")).toContainText(`Ana gave you ${book}.`);
  await expect(ben.page.locator(".prompt")).toContainText(`F: drop ${book}`);
  await ben.page.keyboard.press("KeyF");
  await expect(ben.page.locator(".prompt")).not.toContainText("F: drop");
});

test("things are put away in a cupboard, and nobody is told what is in there", async ({ browser, request }) => {
  test.setTimeout(240_000);
  const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
  const ana = await Player.join(browser, path, "Ana");
  const id = ana.objectOnTheWayTo("fix_cupboard");
  const what = nameOf(id);
  const prompt = ana.page.locator(".prompt");
  await ana.walkTo(ana.objectAt(id), 1);
  await ana.page.keyboard.press("KeyE");
  await expect(prompt).toContainText(`F: drop ${what}`);

  expect(ana.status("fix_cabin_door")).toBe("closed");
  await ana.walkToFixture("fix_cupboard"); // opens the cabin door on the way
  expect(ana.status("fix_cabin_door")).toBe("open");
  await expect(prompt).toContainText("E: open the kitchen cupboard");
  await ana.page.keyboard.press("KeyE");
  await expect(prompt).toContainText(`E: put ${what} in the kitchen cupboard`);
  await ana.page.keyboard.press("KeyE");
  await ana.page.keyboard.press("Shift+KeyE");
  await expect.poll(() => ana.status("fix_cupboard")).toBe("closed");
  await expect.poll(() => ana.knows(id)).toBe(false);
  await expect(prompt).toContainText("E: open the kitchen cupboard"); // the page has caught up

  await ana.page.keyboard.press("KeyE");
  await expect(prompt).toContainText(`take ${what}`);
  await ana.page.keyboard.press("KeyE");
  await expect(prompt).toContainText(`F: drop ${what}`);
});

test("the strongbox is locked until somebody brings the key or the axe", async ({ browser, request }) => {
  test.setTimeout(300_000);
  const [ana, tool] = await luckyRoom(request, async (path) => {
    const player = await Player.join(browser, path, "Ana");
    const found = ["obj_key", "obj_axe"].find((id) => player.knownObjects().includes(id));
    if (found) return [player, found] as const;
    await player.page.context().close();
    return undefined;
  });
  const prompt = ana.page.locator(".prompt");
  await ana.walkTo(ana.objectAt(tool), 1);
  await ana.page.keyboard.press("KeyE");
  await expect(prompt).toContainText(`F: drop ${nameOf(tool)}`);
  await ana.walkToFixture("fix_strongbox");
  await expect(prompt).toContainText("The iron strongbox is locked.");
  await ana.page.keyboard.press("KeyE");
  await expect(ana.page.locator(".toasts")).toContainText("It takes a heavy iron key, or a rusty axe.");
  await expect(prompt).toContainText(new RegExp(`R: (unlock|break open) the iron strongbox with ${nameOf(tool)}`));
  await ana.page.keyboard.press("KeyR");
  await expect.poll(() => ana.status("fix_strongbox"), { timeout: 15_000 }).toBe("open");
  await expect(prompt).toContainText(new RegExp(`E: put ${nameOf(tool)} in the iron strongbox and take`));
});

test("lighting the campfire is a goal, and everybody sees it burn", async ({ browser, request, baseURL }, testInfo) => {
  test.setTimeout(240_000);
  const [seat] = await luckyRound(
    request,
    baseURL!,
    ["Ana"],
    ([s]) => s!.goal === "Light the campfire" && s!.objects.includes("obj_tinderbox"),
  );
  const ana = await Player.takeOver(browser, seat!);
  const ben = await Player.join(browser, seat!.path, "Ben");
  const prompt = ana.page.locator(".prompt");
  await expect(ana.page.locator(".goal")).toHaveText("Your secret goal: Light the campfire");
  await ana.walkToFixture("fix_campfire", 1.8);
  await expect(prompt).toContainText("The campfire is out. It takes a tin tinderbox, or a dented brass lantern that is lit.");

  await ana.walkTo(ana.objectAt("obj_tinderbox"), 1);
  await ana.page.keyboard.press("KeyE");
  await expect(prompt).toContainText("F: drop a tin tinderbox");
  await ana.walkToFixture("fix_campfire", 1.8);
  await expect(prompt).toContainText("R: light the campfire with a tin tinderbox");
  await ana.page.keyboard.press("KeyR");
  await expect(ana.page.locator(".goal")).toHaveText("Done: Light the campfire");
  await expect.poll(() => ben.status("fix_campfire")).toBe("burning");
  await ana.page.screenshot({ path: testInfo.outputPath("fire.png") });
});
