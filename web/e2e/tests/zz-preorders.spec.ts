// Preorders (docs/plugins/ani-colle.md, step 4): the tile's lines, the attention items and the
// one-tap "Arrived". The dates are far enough in the past that they stay due whenever it runs.
// Named zz- so it runs after the files that expect an empty library.
import { type BrowserContext, devices, expect, test } from "@playwright/test";
import { issueSetupToken } from "../env";

type State = Awaited<ReturnType<BrowserContext["storageState"]>>;
let session: State;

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

const SHOT = process.env.ANI_COLLE_SHOTS; // a folder: the run also saves screenshots
const AT = "2026-01-01T00:00:00Z";

async function put(
  context: BrowserContext,
  id: string,
  body: Record<string, unknown>,
) {
  const response = await context.request.put(`/api/library/items/${id}`, {
    headers: { "X-Lifeboard-CSRF": "1" },
    data: {
      creators: [],
      collection_ids: [],
      quantity: 1,
      created_at: AT,
      updated_at: AT,
      ...body,
    },
  });
  expect(response.ok()).toBe(true);
}

// Two preorders for each of the two tests, so the second does not find the first one's gone.
async function seed(context: BrowserContext, n: number) {
  const id = (k: number) => `0e000000-0000-4000-8000-00000000000${n * 2 + k}`;
  // Released in October 2026: "Did it arrive?" has been due since then.
  await put(context, id(0), {
    kind: "figure",
    status: "preordered",
    title: `Frieren 1/7 preorder ${n}`,
    franchise: "Frieren",
    release: "2026-10",
    attrs: { characters: ["Frieren"], maker: "Good Smile" },
  });
  // A payment that fell due long ago and was never marked paid.
  await put(context, id(1), {
    kind: "goods",
    status: "preordered",
    title: `Fern acrylic stand preorder ${n}`,
    franchise: "Frieren",
    attrs: {
      characters: ["Fern"],
      type: "acrylic stand",
      payment_due: "2026-12-01",
    },
  });
}

// The phone's home shows each app's tile; the desktop's shows the attention items.
for (const [n, name, size] of [
  [
    0,
    "phone",
    { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } },
  ],
  [1, "desktop", { viewport: { width: 1280, height: 800 } }],
] as const) {
  test(`${name}: the preorder reminders, then Arrived`, async ({ browser }) => {
    const context = await browser.newContext({
      ...size,
      storageState: session,
    });
    const page = await context.newPage();
    const shot = async (what: string) => {
      if (SHOT) await page.screenshot({ path: `${SHOT}/${name}-${what}.png` });
    };
    await seed(context, n);
    const title = `Frieren 1/7 preorder ${n}`;
    await page.goto("/");

    // The summary ran at the real time, so these dates are past, whatever the day.
    const arrival = page.getByText(`Did it arrive? ${title}`);
    const payment = page.getByText(
      `Payment overdue: Fern acrylic stand preorder ${n}`,
    );
    if (name === "phone") {
      const tile = page.getByRole("region", { name: "Tiles" });
      await expect(tile.getByText("1 preorder to check")).toBeVisible();
      await expect(tile.getByText("1 payment due")).toBeVisible();
    } else {
      await expect(arrival).toBeVisible();
      await expect(payment).toBeVisible();
    }
    await shot("home");

    // Each opens the library; the item is one tap away there.
    await page.goto("/apps/library");
    if (name === "phone") {
      await page.getByRole("button", { name: "On order", exact: true }).tap();
      await page.getByRole("button", { name: new RegExp(title) }).tap();
    } else {
      await page.getByRole("row", { name: new RegExp(title) }).click();
    }
    await expect(
      page.getByRole("button", { name: "Still waiting", exact: true }),
    ).toBeVisible();
    await shot("detail");
    const arrived = page.getByRole("button", { name: "Arrived", exact: true });
    if (name === "phone") await arrived.tap();
    else await arrived.click();
    await expect(page.getByRole("status")).toHaveText("Saved");
    await expect(arrived).toHaveCount(0);

    // Once it arrived, its reminder is gone; the payment one is not.
    await page.goto("/");
    if (name === "phone") {
      const tile = page.getByRole("region", { name: "Tiles" });
      await expect(tile.getByText("1 payment due")).toBeVisible();
      await expect(tile.getByText(/preorders? to check/)).toHaveCount(0);
    } else {
      await expect(payment).toBeVisible();
      await expect(arrival).toHaveCount(0);
    }
    await shot("home-after");
    await context.close();
  });
}
