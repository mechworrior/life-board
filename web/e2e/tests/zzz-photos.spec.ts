// Photos of an item (step 5, online part): added, resized on the device, seen large, deleted.
// Named zzz- so it runs last: it adds items, and the files before it count them.
import { deflateSync } from "node:zlib";
import {
  type BrowserContext,
  devices,
  expect,
  type Page,
  test,
} from "@playwright/test";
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

const SHOT = process.env.PHOTO_SHOTS; // a folder: the run also saves screenshots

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

// A real PNG the browser can decode: diagonal colour bands, so a resize is visible.
function png(width: number, height: number): Buffer {
  const rows = Buffer.alloc((width * 3 + 1) * height);
  for (let y = 0; y < height; y++) {
    const at = y * (width * 3 + 1) + 1;
    for (let x = 0; x < width; x++) {
      const band = Math.floor((x + y) / 60) % 3;
      rows[at + x * 3 + band] = 220;
      rows[at + x * 3 + ((band + 1) % 3)] = 90;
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
          franchise: "Frieren",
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

const photosOf = (page: Page) =>
  page.evaluate(async () => {
    const res = await fetch("/api/library/photos");
    return (await res.json()).photos as {
      width: number;
      height: number;
      content_type: string;
      url: string;
    }[];
  });

async function addAndSee(
  page: Page,
  scope: ReturnType<Page["locator"]>,
  title: string,
) {
  // 2400 x 1800 is over the 1600 limit, so the device must shrink it before sending.
  await scope.getByTestId("photo-input").setInputFiles({
    name: "figure.png",
    mimeType: "image/png",
    buffer: png(2400, 1800),
  });
  const thumb = scope.getByRole("img", {
    name: `${title} (1 of 1)`,
  });
  await expect(thumb).toBeVisible();
  await expect
    .poll(() => thumb.evaluate((i: HTMLImageElement) => i.naturalWidth))
    .toBeGreaterThan(0);
  const [stored] = await photosOf(page);
  expect(stored.content_type).toBe("image/jpeg");
  expect([stored.width, stored.height]).toEqual([1600, 1200]);
}

async function viewAndDelete(
  page: Page,
  scope: ReturnType<Page["locator"]>,
  shot: (name: string) => Promise<void>,
) {
  await scope.getByRole("button", { name: "View photo 1 of 1" }).click();
  const viewer = page.getByRole("dialog", { name: "Photo" });
  await expect(viewer.getByRole("img")).toBeVisible();
  await expect(viewer.getByRole("button", { name: "Close" })).toBeFocused();
  await shot("viewer");
  page.once("dialog", (d) => void d.accept());
  await viewer.getByRole("button", { name: "Delete photo" }).click();
  await expect(viewer).toHaveCount(0);
  await expect(scope.getByRole("button", { name: /View photo/ })).toHaveCount(
    0,
  );
  expect(await photosOf(page)).toEqual([]);
}

test("phone: add a photo to a figure, see it large, delete it", async ({
  browser,
}) => {
  const context = await browser.newContext({
    ...devices["Pixel 7"],
    viewport: { width: 390, height: 844 },
    storageState: session,
  });
  const page = await context.newPage();
  await page.goto("/");
  await makeItem(page, "Frieren photo phone");
  const shot = async (name: string) => {
    if (SHOT) await page.screenshot({ path: `${SHOT}/phone-${name}.png` });
  };
  await page.goto("/apps/library");
  await page.getByRole("button", { name: /Frieren photo phone/ }).tap();
  const photos = page.getByRole("region", { name: "Photos" });
  await expect(
    photos.getByRole("button", { name: "Take photo" }),
  ).toBeVisible();
  await shot("detail-no-photo");
  await addAndSee(page, photos, "Frieren photo phone");
  await shot("detail-photo");

  // the list shows the photo beside the title
  await page.getByRole("button", { name: "Back", exact: true }).tap();
  await expect(
    page.getByRole("button", { name: /Frieren photo phone/ }).locator("img"),
  ).toBeVisible();
  await shot("list");
  await page.getByRole("button", { name: /Frieren photo phone/ }).tap();
  await viewAndDelete(page, page.getByRole("region", { name: "Photos" }), shot);
  await context.close();
});

test("desktop: add a photo to a figure, see it large, delete it", async ({
  browser,
}) => {
  const context = await browser.newContext({ storageState: session });
  const page = await context.newPage();
  await page.goto("/");
  await makeItem(page, "Frieren photo desktop");
  const shot = async (name: string) => {
    if (SHOT) await page.screenshot({ path: `${SHOT}/desktop-${name}.png` });
  };
  await page.goto("/apps/library");
  await page
    .getByRole("cell", { name: /Frieren photo desktop/ })
    .first()
    .click();
  const drawer = page.getByRole("dialog", { name: "Item details" });
  await expect(drawer.getByRole("button", { name: "Take photo" })).toHaveCount(
    0,
  ); // a mouse has no camera
  await addAndSee(
    page,
    drawer.getByRole("region", { name: "Photos" }),
    "Frieren photo desktop",
  );
  await shot("drawer-photo");
  await viewAndDelete(
    page,
    drawer.getByRole("region", { name: "Photos" }),
    shot,
  );
  await context.close();
});

test("a file that is not an image is refused with a message", async ({
  browser,
}) => {
  const context = await browser.newContext({ storageState: session });
  const page = await context.newPage();
  await page.goto("/");
  await makeItem(page, "Frieren photo refused");
  await page.goto("/apps/library");
  await page
    .getByRole("cell", { name: /Frieren photo refused/ })
    .first()
    .click();
  const photos = page
    .getByRole("dialog", { name: "Item details" })
    .getByRole("region", { name: "Photos" });
  await photos.getByTestId("photo-input").setInputFiles({
    name: "notes.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("not a picture"),
  });
  await expect(photos.getByRole("alert")).toContainText("could not be read");
  expect(await photosOf(page)).toEqual([]);
  await context.close();
});
