import {
  type BrowserContext,
  type BrowserContextOptions,
  devices,
  expect,
  type Locator,
  type Page,
  test,
} from "@playwright/test";
import { BASE_URL, issueSetupToken } from "../env";

const PHONES = [
  { width: 360, height: 640 },
  { width: 412, height: 915 },
  { width: 390, height: 844 },
];

// Only our own server, and never its NDL lookups (serve.mjs also cuts the server off).
async function stayLocal(context: BrowserContext) {
  await context.route(
    (url) => url.origin !== BASE_URL,
    (route) => route.abort(),
  );
  await context.route("**/api/library/lookup?*", (route) =>
    route.fulfill({ json: { status: "unavailable", isbn13: "" } }),
  );
  await context.route("**/api/library/check-owned?*", (route) =>
    route.fulfill({ json: { verdict: "not_found", items: [] } }),
  );
}

// Every phone size can tap the button: a trial tap fails when another element covers it.
async function expectTappable(page: Page, ...buttons: Locator[]) {
  for (const size of PHONES) {
    await page.setViewportSize(size);
    for (const button of buttons)
      await button.tap({ trial: true, timeout: 5000 });
  }
}

test("a book added on the phone shows on the desktop, can be found, edited and deleted", async ({
  browser,
}) => {
  const open = async (options: BrowserContextOptions) => {
    const context = await browser.newContext(options);
    await stayLocal(context);
    return { context, page: await context.newPage() };
  };

  const desktop = await open({});
  await desktop.context.credentials.install();
  await desktop.page.goto("/login");
  await desktop.page.getByLabel("Setup token").fill(issueSetupToken());
  await desktop.page.getByRole("button", { name: "Set up passkey" }).click();
  await expect(desktop.page).toHaveURL("/");
  const phone = await open({
    ...devices["Pixel 7"],
    viewport: PHONES[0],
    storageState: await desktop.context.storageState(),
  });
  const title = "Yotsuba Nine";

  // add on the phone
  await phone.page.goto("/");
  await phone.page.getByRole("button", { name: /Ani Colle: Add$/ }).tap();
  const sheet = phone.page.getByRole("dialog");
  await sheet.getByRole("button", { name: "No ISBN" }).tap();
  await sheet.getByLabel("Title", { exact: true }).fill(title);
  await sheet.getByRole("button", { name: "Save" }).tap();
  await expect(sheet.getByText(`Saved: ${title}`)).toBeVisible();
  await sheet.getByRole("button", { name: "Close" }).tap();
  await expect(
    phone.page.getByRole("region", { name: "Tiles" }).getByText(title),
  ).toBeVisible();

  // visible on the desktop, and search finds it
  await desktop.page.goto("/apps/library");
  const row = desktop.page.getByRole("row", { name: new RegExp(title) });
  await expect(row).toBeVisible();
  const search = desktop.page.getByLabel("Search");
  await search.fill("no such book");
  await expect(desktop.page.getByText("No items found.")).toBeVisible();
  await search.fill("yotsuba");
  await expect(row).toBeVisible();

  // edit on the phone with real taps
  await phone.page.goto("/apps/library");
  await phone.page.getByRole("button", { name: title }).tap();
  const save = phone.page.getByRole("button", { name: "Save" });
  const remove = phone.page.getByRole("button", { name: "Delete" });
  await expectTappable(phone.page, save, remove);
  const longTitle = `${title} ${"x".repeat(200)}`;
  await phone.page.getByLabel("Title", { exact: true }).fill(longTitle);
  await phone.page.getByLabel("Location").fill("Shelf 9");
  await save.tap();
  await expect(phone.page.getByRole("status")).toHaveText("Saved");
  await expect(phone.page).toHaveURL("/apps/library");
  await expect(phone.page.getByRole("heading", { level: 3 })).toHaveText(
    longTitle,
  );
  // a long title leaves Back on the screen
  const back = phone.page.getByRole("button", { name: "Back" });
  const box = await back.boundingBox();
  expect((box?.x ?? Infinity) + (box?.width ?? 0)).toBeLessThanOrEqual(390);
  await desktop.page.reload();
  await expect(row.getByRole("cell", { name: "Shelf 9" })).toBeVisible();

  // delete on the phone
  phone.page.once("dialog", (dialog) => dialog.accept());
  await remove.tap();
  await expect(phone.page.getByText("No items found.")).toBeVisible();
  await desktop.page.reload();
  await expect(desktop.page.getByText("No items found.")).toBeVisible();

  await phone.context.close();
  await desktop.context.close();
});
