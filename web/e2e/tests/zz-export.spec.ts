// Export and spend (docs/plugins/ani-colle.md, step 6): the Spend view, and the CSV and JSON
// downloads. Named zz- so it runs after the files that expect an empty library; it looks only
// at its own franchise, since the other files leave rows behind.

import { readFileSync } from "node:fs";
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

// Three rows of one franchise: 15,000 and 2,000 paid, and one owned with no price.
async function seed(context: BrowserContext, n: number) {
  const id = (k: number) => `0f000000-0000-4000-8000-00000000000${n * 3 + k}`;
  const franchise = `ExportTest ${n}`;
  await put(context, id(0), {
    kind: "figure",
    status: "owned",
    title: `=1+1 フリーレン ${n}`,
    franchise,
    price_paid: 15000,
    attrs: { characters: ["フリーレン", "フェルン"], maker: "Good Smile" },
  });
  await put(context, id(1), {
    kind: "goods",
    status: "owned",
    title: `アクリルスタンド ${n}`,
    franchise,
    price_paid: 2000,
    attrs: { type: "acrylic stand" },
  });
  await put(context, id(2), {
    kind: "goods",
    status: "owned",
    title: `No price ${n}`,
    franchise,
  });
  return franchise;
}

for (const [n, name, size] of [
  [
    0,
    "phone",
    { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } },
  ],
  [1, "desktop", { viewport: { width: 1280, height: 800 } }],
] as const) {
  test(`${name}: the Spend view, then the CSV and JSON downloads`, async ({
    browser,
  }) => {
    const context = await browser.newContext({
      ...size,
      storageState: session,
      acceptDownloads: true,
    });
    const page = await context.newPage();
    const shot = async (what: string) => {
      if (SHOT)
        await page.screenshot({
          path: `${SHOT}/${name}-${what}.png`,
          fullPage: true,
        });
    };
    const franchise = await seed(context, n);
    await page.goto("/apps/library");
    await expect(
      page.getByRole("link", { name: "Download CSV" }),
    ).toBeVisible();
    await shot("items");

    await page.getByRole("button", { name: "Spend", exact: true }).click();
    const byFranchise = page.getByRole("region", { name: "By franchise" });
    await expect(
      byFranchise.getByRole("row", { name: new RegExp(franchise) }),
    ).toContainText("¥17,000");
    await expect(page.getByText(/items? ha(s|ve) no price/)).toBeVisible();
    await expect(page.getByRole("region", { name: "By year" })).toBeVisible();
    await expect(page.getByRole("region", { name: "By kind" })).toBeVisible();
    await shot("spend");

    // The CSV: named with the date, UTF-8 with a mark, Japanese intact, a formula quoted.
    const csv = page.waitForEvent("download");
    await page.getByRole("link", { name: "Download CSV" }).click();
    const file = await csv;
    expect(file.suggestedFilename()).toMatch(
      /^ani-colle-\d{4}-\d\d-\d\d\.csv$/,
    );
    const bytes = readFileSync(await file.path());
    expect([...bytes.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
    const text = bytes.toString("utf8");
    expect(text).toContain(`'=1+1 フリーレン ${n}`);
    expect(text).toContain("フリーレン / フェルン");
    expect(text).toContain(`アクリルスタンド ${n}`);

    const json = page.waitForEvent("download");
    await page.getByRole("link", { name: "Download JSON" }).click();
    const doc = JSON.parse(readFileSync(await (await json).path(), "utf8"));
    expect(doc.version).toBe(1);
    expect(
      doc.items.filter((i: { franchise: string }) => i.franchise === franchise),
    ).toHaveLength(3);
    await context.close();
  });
}
