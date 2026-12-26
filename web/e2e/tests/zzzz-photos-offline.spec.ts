// Photos without a connection (step 5, offline part): chosen offline for an item the server has
// and for one still waiting in the offline queue; both reach the server once when the connection
// is back. Named zzzz- so it runs after zzz-photos.spec.ts, last: it adds items.
import { deflateSync } from "node:zlib";
import {
  type BrowserContext,
  devices,
  expect,
  type Page,
  test,
} from "@playwright/test";
import { BASE_URL, issueSetupToken } from "../env";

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

const crcTable = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
function crc32(data: Buffer): number {
  let c = 0xffffffff;
  for (const byte of data) c = crcTable[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(kind: string, body: Buffer): Buffer {
  const head = Buffer.alloc(4);
  head.writeUInt32BE(body.length);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([Buffer.from(kind), body])));
  return Buffer.concat([head, Buffer.from(kind), body, crc]);
}

// A real PNG the browser can decode (the device resizes it before it keeps it).
function png(width: number, height: number, tint: number): Buffer {
  const rows = Buffer.alloc((width * 3 + 1) * height);
  for (let y = 0; y < height; y++) {
    const at = y * (width * 3 + 1) + 1;
    for (let x = 0; x < width; x++) {
      const band = Math.floor((x + y) / 40) % 3;
      rows[at + x * 3 + band] = 220;
      rows[at + x * 3 + ((band + tint) % 3)] = 90;
    }
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr.set([8, 2, 0, 0, 0], 8);
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(rows)),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

async function makeItem(page: Page, title: string) {
  const now = new Date().toISOString();
  return page.evaluate(
    async ([title, now]) => {
      const id = crypto.randomUUID();
      const res = await fetch(`/api/library/items/${id}`, {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
          "X-Lifeboard-CSRF": "1",
        },
        body: JSON.stringify({
          kind: "figure",
          status: "owned",
          title,
          created_at: now,
          updated_at: now,
        }),
      });
      if (!res.ok) throw new Error(`PUT failed: ${res.status}`);
      return id;
    },
    [title, now],
  );
}

// Asked of the server directly, not through the app.
async function serverPhotos(context: BrowserContext) {
  const res = await context.request.get(`${BASE_URL}/api/library/photos`);
  expect(res.ok()).toBe(true);
  return (await res.json()).photos as { item_id: string }[];
}

test("photos added offline, to a saved item and to one still waiting, reach the server once each", async ({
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
  const savedTitle = "Offline photo saved";
  const waitingTitle = "Offline photo waiting";
  const savedId = await makeItem(page, savedTitle);

  // The item the server has: open it while online, then lose the connection.
  const copied = page.waitForResponse(/\/api\/library\/changes/);
  await page.goto("/apps/library");
  await copied;
  await page.getByRole("button", { name: new RegExp(savedTitle) }).tap();
  const strip = page.getByRole("region", { name: "Photos" });
  await expect(strip.getByRole("button", { name: "Add photo" })).toBeEnabled();
  await context.setOffline(true);
  await strip.getByTestId("photo-input").setInputFiles({
    name: "one.png",
    mimeType: "image/png",
    buffer: png(1800, 1200, 1),
  });
  await expect(strip.getByText("Waiting to send")).toBeVisible();
  await expect(strip.getByRole("alert")).toHaveCount(0);
  await expect(
    strip.getByAltText(`${savedTitle} (waiting to send)`),
  ).toBeVisible();

  // A new item, made offline: it waits in the queue, and takes a photo. The page is opened
  // again meanwhile, so the waiting photo has to come from the device, not from memory.
  await page.goto("/");
  await page.getByRole("button", { name: /Ani Colle: Add$/ }).tap();
  const sheet = page.getByRole("dialog");
  await sheet.getByRole("button", { name: "No ISBN" }).tap();
  await sheet.getByLabel("Title", { exact: true }).fill(waitingTitle);
  await sheet.getByRole("button", { name: "Save" }).tap();
  await expect(
    sheet.getByText(`Saved on this device: ${waitingTitle}`),
  ).toBeVisible();
  await sheet.getByRole("button", { name: "Close" }).tap();
  await page.goto("/apps/library");
  await page.getByRole("button", { name: new RegExp(waitingTitle) }).tap();
  const waitingStrip = page.getByRole("region", { name: "Photos" });
  await waitingStrip.getByTestId("photo-input").setInputFiles({
    name: "two.png",
    mimeType: "image/png",
    buffer: png(1200, 1800, 2),
  });
  await expect(waitingStrip.getByText("Waiting to send")).toBeVisible();
  expect(await serverPhotos(context).catch(() => [])).toEqual([]); // offline: nothing sent

  // The connection is back: the item first, then each photo, once.
  await context.setOffline(false);
  await expect
    .poll(async () => (await serverPhotos(context)).length, { timeout: 30_000 })
    .toBe(2);
  const held = await serverPhotos(context);
  const waitingId = (
    await (
      await context.request.get(`${BASE_URL}/api/library/items`, {
        params: { q: waitingTitle },
      })
    ).json()
  ).items[0].id;
  expect(held.map((p) => p.item_id).sort()).toEqual(
    [savedId, waitingId].sort(),
  );
  await expect(waitingStrip.getByText("Waiting to send")).toHaveCount(0);
  await expect(waitingStrip.getByRole("img")).toHaveCount(1);
  // Nothing is sent a second time.
  await page.waitForTimeout(1500);
  expect(await serverPhotos(context)).toHaveLength(2);
  await context.close();
});
