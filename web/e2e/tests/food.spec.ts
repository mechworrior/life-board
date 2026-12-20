import {
  type BrowserContext,
  devices,
  expect,
  type Page,
  test,
} from "@playwright/test";
import { BASE_URL, issueSetupToken } from "../env";

// A zone where it is now between 01:00 and 02:00, so a meal belongs to the day before the
// date on the clock. (A POSIX zone name has the sign the other way round.)
const offset = [...Array(27).keys()]
  .map((n) => n - 12)
  .find((n) => (new Date().getUTCHours() + n + 24) % 24 === 1) as number;
const timezoneId = `Etc/GMT${offset > 0 ? "-" : "+"}${Math.abs(offset)}`;

const isoDay = (hoursAgo: number) =>
  new Date(Date.now() + (offset - hoursAgo) * 3_600_000)
    .toISOString()
    .slice(0, 10);

async function signIn(context: BrowserContext) {
  await context.credentials.install();
  const page = await context.newPage();
  await page.goto("/login");
  await page.getByLabel("Setup token").fill(issueSetupToken());
  await page.getByRole("button", { name: "Set up passkey" }).click();
  await expect(page).toHaveURL("/");
  return page;
}

const dayOf = (page: Page) =>
  page.getByRole("region", { name: "Day", exact: true });

test("meals logged, corrected and deleted offline on the phone: the desktop gets exactly one", async ({
  browser,
}) => {
  // The desktop sets the goal and saves a favourite.
  const desktop = await browser.newContext({ timezoneId });
  const desk = await signIn(desktop);
  await desk.goto("/apps/food");
  await desk.getByLabel("Daily goal in kcal").fill("2000");
  await desk.getByRole("button", { name: "Save" }).click();
  const settings = desk.getByRole("region", { name: "Settings" });
  await expect(settings).toBeVisible();
  // With the keyboard: a saved form must not throw the focus back to the start of the page.
  await expect(dayOf(desk).getByRole("heading")).toBeFocused();
  await settings.getByLabel("Remind me to log dinner from").fill("21:00");
  await settings.getByRole("button", { name: "Save" }).press("Enter");
  await expect(settings.getByText("Saved")).toBeVisible();
  await expect(settings.getByRole("button", { name: "Save" })).toBeFocused();
  await dayOf(desk).getByRole("button", { name: "Log meal" }).click();
  await desk.getByLabel("kcal", { exact: true }).fill("300");
  await desk.getByLabel("Name (optional)").fill("Toast");
  await desk.getByRole("combobox", { name: "Meal" }).selectOption("breakfast");
  await desk.getByLabel("Save as favourite").check();
  await dayOf(desk).getByRole("button", { name: "Save" }).click();
  await expect(desk.getByText(/^Saved: Breakfast: Toast/)).toBeVisible();
  // Only the favourite is wanted here.
  desk.on("dialog", (dialog) => dialog.accept());
  await dayOf(desk).getByRole("button", { name: /Toast/ }).click();
  await dayOf(desk).getByRole("button", { name: "Delete" }).press("Enter");
  await expect(desk.getByText("No meals logged.")).toBeVisible();
  await expect(dayOf(desk).getByRole("heading")).toBeFocused();

  // The phone has opened the app once, then loses its connection.
  const context = await browser.newContext({
    ...devices["Pixel 7"],
    timezoneId,
    serviceWorkers: "allow",
    storageState: await desktop.storageState(),
  });
  const phone = await context.newPage();
  phone.on("dialog", (dialog) => dialog.accept());
  const pulled = phone.waitForResponse(/\/api\/food\/log/);
  await phone.goto("/");
  await pulled;
  await phone.waitForFunction(() => navigator.serviceWorker?.controller);
  await expect(phone.getByText("0 of 2,000 kcal")).toBeVisible();
  await context.setOffline(true);

  const sheet = phone.getByRole("dialog");
  await phone.getByRole("button", { name: /Log meal/ }).tap();
  await sheet.getByRole("button", { name: /Toast/ }).tap();
  await expect(sheet.getByRole("combobox", { name: "Meal" })).toHaveValue(
    "dinner",
  );
  await expect(sheet.getByLabel("Day", { exact: true })).toHaveValue(isoDay(4));
  expect(isoDay(4)).not.toBe(isoDay(0)); // it is after midnight, before 04:00
  await sheet.getByRole("button", { name: "Save" }).tap();
  await expect(sheet.getByText(/^Saved on this device/)).toBeVisible();
  await sheet.getByRole("button", { name: "Log another" }).tap();
  await sheet.getByLabel("kcal", { exact: true }).fill("999");
  await sheet.getByRole("button", { name: "Save" }).tap();
  await expect(sheet.getByText(/^Saved on this device.*999/)).toBeVisible();
  await sheet.getByRole("button", { name: "Close" }).tap();
  await expect(
    phone.getByText("+1,299 kcal waiting on this phone"),
  ).toBeVisible();

  await phone.goto("/apps/food");
  const day = dayOf(phone);
  await day.getByRole("button", { name: /Toast/ }).tap();
  await day.getByLabel("kcal", { exact: true }).fill("350");
  await day.getByRole("button", { name: "Save" }).tap();
  await day.getByRole("button", { name: /999 kcal/ }).tap();
  await day.getByRole("button", { name: "Delete" }).tap();
  await expect(day.getByRole("listitem")).toHaveCount(1);
  await expect(day.getByText("350 of 2,000 kcal")).toBeVisible();
  await expect(day.getByText("Waiting to send")).toBeVisible();

  await context.setOffline(false);
  await expect(
    phone.getByRole("link", { name: "Sync", exact: true }),
  ).toBeVisible();

  // The server has one meal on the phone's day, and the desktop shows it.
  const answer = await desktop.request.get(`${BASE_URL}/api/food/log`, {
    params: { start: "2000-01-01", end: "2099-12-31" },
  });
  expect((await answer.json()).meals).toMatchObject([
    { day: isoDay(4), slot: "dinner", name: "Toast", kcal: 350 },
  ]);
  await desk.reload();
  await expect(dayOf(desk).getByRole("listitem")).toHaveCount(1);
  await expect(dayOf(desk).getByText("350 of 2,000 kcal")).toBeVisible();
  await context.close();
  await desktop.close();
});
