import {
  type BrowserContext,
  devices,
  expect,
  type Page,
  test,
} from "@playwright/test";
import { issueSetupToken } from "../env";

async function signIn(context: BrowserContext) {
  await context.credentials.install();
  const page = await context.newPage();
  await page.goto("/login");
  await page.getByLabel("Setup token").fill(issueSetupToken());
  await page.getByRole("button", { name: "Set up passkey" }).click();
  await expect(page).toHaveURL("/");
  return page;
}

const thisWeek = (page: Page) =>
  page.getByRole("region", { name: "This week", exact: true });

test("a workout logged offline on the phone: the desktop's count goes up by exactly one", async ({
  browser,
}) => {
  // The desktop sets the goal and has one workout.
  const desktop = await browser.newContext();
  const desk = await signIn(desktop);
  await desk.goto("/apps/fitness");
  await desk.getByLabel("Workouts per week").fill("3");
  await desk.getByRole("button", { name: "Save" }).click();
  await expect(desk.getByRole("region", { name: "Settings" })).toBeVisible();
  const week = thisWeek(desk);
  await week.getByRole("button", { name: "Log workout" }).click();
  await week.getByLabel("Kind (optional)").fill("Swim");
  await week.getByRole("button", { name: "Save" }).click();
  await expect(week.getByText(/^Saved: Swim/)).toBeVisible();
  await expect(week.getByText("1 of 3 workouts")).toBeVisible();

  // The phone has opened the app once, then loses its connection.
  const context = await browser.newContext({
    ...devices["Pixel 7"],
    serviceWorkers: "allow",
    storageState: await desktop.storageState(),
  });
  const phone = await context.newPage();
  phone.on("dialog", (dialog) => dialog.accept());
  const pulled = phone.waitForResponse(/\/api\/fitness\/log/);
  await phone.goto("/");
  await pulled;
  await phone.waitForFunction(() => navigator.serviceWorker?.controller);
  await expect(phone.getByText("1 of 3 workouts this week")).toBeVisible();
  await context.setOffline(true);

  const sheet = phone.getByRole("dialog");
  await phone.getByRole("button", { name: /Log workout/ }).tap();
  await sheet.getByRole("button", { name: "Swim" }).tap();
  await sheet.getByLabel("Minutes (optional)").fill("30");
  await sheet.getByRole("button", { name: "Save" }).dblclick();
  await expect(
    sheet.getByText(/^Saved on this device: Swim, 30 min/),
  ).toBeVisible();
  await sheet.getByRole("button", { name: "Log another" }).tap();
  await sheet.getByLabel("Kind (optional)").fill("Mistake");
  await sheet.getByRole("button", { name: "Save" }).tap();
  await expect(sheet.getByText(/^Saved on this device: Mistake/)).toBeVisible();
  await sheet.getByRole("button", { name: "Close" }).tap();
  await expect(
    phone.getByText("+2 workouts waiting on this phone"),
  ).toBeVisible();

  // One is corrected and the other deleted, still offline.
  await phone.goto("/apps/fitness");
  const local = thisWeek(phone);
  await expect(local.getByText("3 of 3 workouts")).toBeVisible();
  await local.getByRole("button", { name: /Mistake/ }).tap();
  await local.getByRole("button", { name: "Delete" }).tap();
  await local.getByRole("button", { name: /Swim.*30 min/ }).tap();
  await local.getByLabel("Minutes (optional)").fill("45");
  await local.getByRole("button", { name: "Save" }).tap();
  await expect(local.getByText("2 of 3 workouts")).toBeVisible();
  await expect(local.getByText("1 still to be sent.")).toBeVisible();

  await context.setOffline(false);
  await expect(
    phone.getByRole("link", { name: "Sync", exact: true }),
  ).toBeVisible();
  await desk.reload();
  await expect(week.getByText("2 of 3 workouts")).toBeVisible();
  await expect(week.getByRole("listitem")).toHaveCount(2);
  await expect(week.getByRole("button", { name: /45 min/ })).toBeVisible();
  await context.close();
  await desktop.close();
});
