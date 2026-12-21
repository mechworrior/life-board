// Named zz- so it runs after library.spec.ts, which expects an empty library. The items made
// here stay in the run's database, as do the books of the files before it.
import { type BrowserContext, devices, expect, test } from "@playwright/test";
import { BASE_URL, issueSetupToken } from "../env";

type State = Awaited<ReturnType<BrowserContext["storageState"]>>;
let session: State;

// One passkey sign-in for the file.
test.beforeAll(async ({ browser }) => {
  const context = await browser.newContext();
  await context.credentials.install();
  const page = await context.newPage();
  await page.goto("/login");
  await page.getByLabel("Setup token").fill(issueSetupToken());
  await page.getByRole("button", { name: "Set up passkey" }).click();
  await expect(page).toHaveURL("/");
  session = await context.storageState();
  await context.close();
});

const FIGURE_JAN = "4900000000023";
const BLIND_JAN = "4900000000030";
const SHOT = process.env.ANI_COLLE_SHOTS; // a folder: the run also saves screenshots

test("figures and goods: added on the phone, checked offline by JAN", async ({
  browser,
}) => {
  const context = await browser.newContext({
    ...devices["Pixel 7"],
    viewport: { width: 390, height: 844 },
    serviceWorkers: "allow",
    storageState: session,
  });
  await context.route(
    ({ hostname }) => hostname !== "localhost",
    (route) => route.abort(),
  );
  const page = await context.newPage();
  const pulled = page.waitForResponse(/\/api\/library\/changes/);
  await page.goto("/");
  await pulled;
  await page.waitForFunction(() => navigator.serviceWorker?.controller);
  const shot = async (name: string) => {
    if (SHOT) await page.screenshot({ path: `${SHOT}/phone-${name}.png` });
  };

  // a figure: the kind first, then the JAN, then its fields
  await page.getByRole("button", { name: /Ani Colle: Add$/ }).tap();
  const sheet = page.getByRole("dialog");
  await shot("add-kind");
  await sheet.getByRole("button", { name: "Figure", exact: true }).tap();
  await sheet.getByLabel("JAN").fill(FIGURE_JAN);
  await sheet.getByRole("button", { name: "Continue", exact: true }).tap();
  await sheet.getByLabel("Title", { exact: true }).fill("Frieren 1/7 scale");
  await sheet.getByLabel("Franchise").fill("Frieren");
  await sheet.getByLabel("Characters").fill("Frieren");
  await sheet.getByText("More details").tap();
  await sheet.getByLabel("Maker").fill("Good Smile");
  await sheet.getByLabel("Price paid (yen)").fill("14300");
  await sheet.getByLabel("Quantity").fill("2");
  await shot("add-figure");
  await sheet.getByRole("button", { name: "Save", exact: true }).tap();
  await expect(sheet.getByText("Saved: Frieren 1/7 scale")).toBeVisible();

  // goods, a blind box, with an 8 digit JAN typed for another one afterwards
  await sheet.getByRole("button", { name: "Add another", exact: true }).tap();
  await sheet.getByRole("button", { name: "Goods", exact: true }).tap();
  await sheet.getByLabel("JAN").fill(BLIND_JAN);
  await sheet.getByRole("button", { name: "Continue", exact: true }).tap();
  await sheet.getByLabel("Title", { exact: true }).fill("Can badge");
  await sheet.getByLabel("Characters").fill("Fern");
  await sheet.getByText("More details").tap();
  await sheet.getByLabel("Type").selectOption("can badge");
  await sheet.getByLabel("Blind box (a random item)").check();
  await shot("add-goods");
  await sheet.getByRole("button", { name: "Save", exact: true }).tap();
  await expect(sheet.getByText("Saved: Can badge")).toBeVisible();
  await sheet.getByRole("button", { name: "Add another", exact: true }).tap();
  await sheet.getByRole("button", { name: "Figure", exact: true }).tap();
  await sheet.getByLabel("JAN").fill("49123456");
  await sheet.getByRole("button", { name: "Continue", exact: true }).tap();
  await expect(sheet.getByText(/JAN 49123456/)).toBeVisible();
  await sheet.getByRole("button", { name: "Close", exact: true }).tap();

  // the list: Books leave them out, Figures group them
  const copied = page.waitForResponse(/\/api\/library\/changes/);
  await page.goto("/apps/library");
  await copied;
  await expect(
    page.getByRole("button", { name: /Frieren 1\/7/ }),
  ).toBeVisible();
  await shot("list-all");
  await page.getByRole("button", { name: "Books", exact: true }).tap();
  await expect(page.getByRole("button", { name: /Frieren 1\/7/ })).toHaveCount(
    0,
  );
  await page.getByRole("button", { name: "Figures", exact: true }).tap();
  await expect(page.getByRole("heading", { name: "Frieren" })).toBeVisible();
  await shot("list-figures");
  await page.getByRole("button", { name: /Frieren 1\/7/ }).tap();
  await expect(page.getByLabel("Maker")).toHaveValue("Good Smile");
  await expect(
    page.getByRole("button", { name: "Split one copy off", exact: true }),
  ).toBeVisible();
  await shot("detail-figure");
  await page
    .getByRole("button", { name: "Split one copy off", exact: true })
    .tap();
  await expect(page.getByText("One copy now has its own row.")).toBeVisible();
  await page.getByRole("button", { name: "Back", exact: true }).tap();
  await expect(page.getByRole("button", { name: /Frieren 1\/7/ })).toHaveCount(
    2,
  );

  // offline: a normal JAN is owned, the blind one is maybe
  const again = page.waitForResponse(/\/api\/library\/changes/);
  await page.reload();
  await again;
  await context.setOffline(true);
  await page.goto("/");
  await page.getByRole("button", { name: /Check owned/ }).tap();
  const check = page.getByRole("dialog");
  await check.getByRole("button", { name: "Figure", exact: true }).tap();
  await check.getByLabel("JAN or title").fill(FIGURE_JAN);
  await check.getByRole("button", { name: "Check", exact: true }).tap();
  await expect(check.getByRole("status")).toHaveText("Already owned");
  await expect(check.getByText(/Offline answer/)).toBeVisible();
  await shot("check-owned");
  await check.getByRole("button", { name: "Goods", exact: true }).tap();
  await check.getByLabel("JAN or title").fill(BLIND_JAN);
  await check.getByRole("button", { name: "Check", exact: true }).tap();
  await expect(check.getByRole("status")).toHaveText("Same box");
  await expect(check.getByText("You have: Fern.")).toBeVisible();
  await shot("check-blind");
  await check.getByLabel("JAN or title").fill("4500000000018");
  await check.getByRole("button", { name: "Check", exact: true }).tap();
  await expect(check.getByRole("status")).toHaveText(
    "Not in the copy on this device",
  );
  await context.close();
  expect(BASE_URL).toBeTruthy();
});

test("the desktop lists them by kind and opens a figure in its own form", async ({
  browser,
}) => {
  const context = await browser.newContext({ storageState: session });
  const page = await context.newPage();
  await page.goto("/apps/library");
  const kind = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await expect(page.getByRole("row", { name: /Can badge/ })).toBeVisible();
  if (SHOT) await page.screenshot({ path: `${SHOT}/desktop-list-all.png` });
  await kind("Books").click();
  await expect(page.getByRole("row", { name: /Frieren 1\/7/ })).toHaveCount(0);
  await expect(page.getByRole("row", { name: /Can badge/ })).toHaveCount(0);
  await kind("Goods").click();
  await expect(page.getByRole("row", { name: /Can badge/ })).toBeVisible();
  await expect(page.getByRole("row", { name: /Frieren 1\/7/ })).toHaveCount(0);
  await kind("Figures").click();
  await page.getByLabel("Group by").selectOption("line");
  await expect(page.getByRole("heading", { name: "No line" })).toBeVisible();
  await page
    .getByRole("row", { name: /Frieren 1\/7/ })
    .first()
    .click();
  const detail = page.getByRole("dialog", { name: "Item details" });
  await expect(detail.getByLabel("Maker")).toHaveValue("Good Smile");
  await expect(detail.getByLabel("Volume")).toHaveCount(0);
  if (SHOT)
    await page.screenshot({ path: `${SHOT}/desktop-detail-figure.png` });
  await context.close();
});
