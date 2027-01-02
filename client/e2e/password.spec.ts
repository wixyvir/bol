import { expect, test } from "@playwright/test";
import { lockedPort, roomPassword } from "../playwright.config";

const locked = `http://127.0.0.1:${lockedPort}`;

test("the server's password is asked to create a room, not to join it", async ({ page, browser }) => {
  await page.goto(locked);
  const password = page.getByLabel("Password");
  const create = page.getByRole("button", { name: "Create a room" });
  await password.fill("open barley");
  await create.click();
  await expect(page.getByRole("alert")).toHaveText("Wrong password.");
  await password.fill(roomPassword);
  await create.click();
  await expect(page).toHaveURL(/\/r\/\w+$/);

  const friend = await (await browser.newContext()).newPage();
  await friend.goto(page.url());
  await expect(friend.getByRole("button", { name: "Join" })).toBeVisible();
  await expect(friend.getByLabel("Password")).toHaveCount(0);
});

test("without a server password the landing page asks for none", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Create a room" })).toBeVisible();
  await expect(page.getByLabel("Password")).toHaveCount(0);
});
