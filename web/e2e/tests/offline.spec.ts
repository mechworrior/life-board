import {
  type BrowserContext,
  devices,
  expect,
  type Page,
  test,
} from "@playwright/test";
import { BASE_URL, issueSetupToken } from "../env";
import { type ServerProxy, startProxy } from "../proxy";

type State = Awaited<ReturnType<BrowserContext["storageState"]>>;
let session: State;
let proxy: ServerProxy;

// One passkey sign-in for the file; every test then gets its own device.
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
test.beforeEach(async () => {
  proxy = await startProxy();
});
test.afterEach(() => proxy.close());

const OFFLINE = "showing what this device last loaded";
const phone = {
  ...devices["Pixel 7"],
  serviceWorkers: "allow" as const,
};

// A phone that has opened the app once: the worker is in charge and the first copy is complete.
async function visited(
  browser: import("@playwright/test").Browser,
  url = BASE_URL,
) {
  const context = await browser.newContext({
    ...phone,
    baseURL: url,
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
  return { context, page };
}

async function startSaving(page: Page, title: string) {
  await page.getByRole("button", { name: /Ani Colle: Add$/ }).tap();
  const sheet = page.getByRole("dialog");
  await sheet.getByRole("button", { name: "No ISBN" }).tap();
  await sheet.getByLabel("Title", { exact: true }).fill(title);
  await sheet.getByRole("button", { name: "Save" }).tap();
}

async function addBook(page: Page, title: string, saved: string) {
  await startSaving(page, title);
  const sheet = page.getByRole("dialog");
  await expect(sheet.getByText(`${saved}: ${title}`)).toBeVisible();
  await sheet.getByRole("button", { name: "Close" }).tap();
}

const unsent = (page: Page, n: number) =>
  page.getByRole("link", { name: `Sync, ${n} unsent` });
const allSent = (page: Page) =>
  page.getByRole("link", { name: "Sync", exact: true });

// Asked of the server directly, not through the app.
async function rowsOnServer(context: BrowserContext, title: string) {
  const response = await context.request.get(`${BASE_URL}/api/library/items`, {
    params: { q: title },
  });
  expect(response.ok()).toBe(true);
  return (await response.json()).items.length;
}

test("a book added offline is pending, survives a reload, and is sent exactly once", async ({
  browser,
}) => {
  const { context, page } = await visited(browser);
  const title = "Offline Alpha";

  await context.setOffline(true);
  await addBook(page, title, "Saved on this device");
  await expect(unsent(page, 1)).toBeVisible();

  await page.reload();
  await expect(page.getByText(OFFLINE)).toBeVisible();
  await expect(unsent(page, 1)).toBeVisible();
  await unsent(page, 1).tap();
  await expect(page.getByText(title)).toBeVisible();
  await expect(page.getByText("Waiting to send")).toBeVisible();

  await context.setOffline(false);
  await expect(allSent(page)).toBeVisible();
  await expect(page.getByText("Everything is on the server.")).toBeVisible();
  expect(await rowsOnServer(context, title)).toBe(1);
  await page.goto("/apps/library");
  await expect(page.getByRole("button", { name: title })).toHaveCount(1);
  await expect(page.getByText("Waiting to send")).toHaveCount(0);
  await context.close();
});

test("opened offline: any page, the list and check-owned work from this device", async ({
  browser,
}) => {
  const { context, page } = await visited(browser);
  await addBook(page, "Copied Beta 3", "Saved");
  const pulled = page.waitForResponse(/\/api\/library\/changes/);
  await page.reload();
  await pulled;

  await context.setOffline(true);
  await page.goto("/apps/library");
  await expect(page.getByRole("button", { name: /Copied Beta/ })).toBeVisible();
  await expect(page.getByText(/copy on this device/)).toBeVisible();

  await page.goto("/");
  await page.getByRole("button", { name: /Check owned/ }).tap();
  const sheet = page.getByRole("dialog");
  const check = async (title: string) => {
    await sheet.getByLabel("ISBN or title").fill(title);
    await sheet.getByRole("button", { name: "Check", exact: true }).tap();
  };
  await check("copied beta 3");
  await expect(sheet.getByRole("status")).toHaveText("Already owned");
  await expect(sheet.getByText(/Offline answer/)).toBeVisible();
  await check("copied beta 4");
  await expect(sheet.getByRole("status")).toHaveText(
    "Not in the copy on this device",
  );
  await context.close();
});

test("two tabs send a waiting book once", async ({ browser }) => {
  const { context, page } = await visited(browser, proxy.url);
  const other = await context.newPage();
  await other.goto("/");
  proxy.rules[""] = "down";
  await addBook(page, "Two Tabs Gamma", "Saved on this device");
  await expect(unsent(other, 1)).toBeVisible(); // the other tab hears of it

  proxy.forwarded.length = 0;
  proxy.rules = {};
  await Promise.all(
    [page, other].map((p) =>
      p.evaluate(() => window.dispatchEvent(new Event("online"))),
    ),
  );
  await expect(allSent(page)).toBeVisible();
  await expect(allSent(other)).toBeVisible();
  expect(proxy.forwarded.filter((p) => p === "/api/sync")).toHaveLength(1);
  expect(await rowsOnServer(context, "Two Tabs Gamma")).toBe(1);
  await context.close();
});

for (const [name, rule] of [
  ["does not answer", "down"],
  ["is down behind its proxy", 502],
] as const)
  test(`online, but the server ${name}: the app opens and books wait`, async ({
    browser,
  }) => {
    const { context, page } = await visited(browser, proxy.url);
    const title = `Server Down ${rule}`;
    proxy.rules[""] = rule;
    await page.reload();
    await expect(page.getByText(OFFLINE)).toBeVisible();
    await addBook(page, title, "Saved on this device");
    await expect(unsent(page, 1)).toBeVisible();

    proxy.rules = {};
    await unsent(page, 1).tap();
    await page.getByRole("button", { name: "Send now" }).tap();
    await expect(allSent(page)).toBeVisible();
    await expect(page.getByText(OFFLINE)).toHaveCount(0);
    expect(await rowsOnServer(context, title)).toBe(1);
    await context.close();
  });

test("a save and a sync whose answers are lost still make one row", async ({
  browser,
}) => {
  const { context, page } = await visited(browser, proxy.url);
  proxy.rules = { "/api/library/items/": "lost", "/api/sync": "lost" };
  await addBook(page, "Lost Answer Delta", "Saved on this device");
  await expect
    .poll(() => proxy.forwarded.filter((p) => p === "/api/sync").length)
    .toBeGreaterThan(0);
  await expect(unsent(page, 1)).toBeVisible();

  proxy.rules = {};
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(allSent(page)).toBeVisible();
  expect(await rowsOnServer(context, "Lost Answer Delta")).toBe(1);
  await context.close();
});

// Another device changes a book, given the server's row.
async function editElsewhere(
  context: BrowserContext,
  title: string,
  change: object,
) {
  const row = await onServer(context, title);
  const { id, ...fields } = row;
  const response = await context.request.put(
    `${BASE_URL}/api/library/items/${id}`,
    {
      data: { ...fields, ...change, updated_at: new Date().toISOString() },
      headers: { "X-Lifeboard-CSRF": "1" },
    },
  );
  expect(response.ok()).toBe(true);
}
async function onServer(context: BrowserContext, title: string) {
  const response = await context.request.get(`${BASE_URL}/api/library/items`, {
    params: { q: title },
  });
  const { items } = await response.json();
  expect(items).toHaveLength(1);
  return items[0];
}

for (const [state, how] of [
  ["waiting", "with a connection"],
  ["kept", "with a connection"],
  ["waiting", "offline"],
])
  test(`a save whose answer was lost, changed on another device, then edited here ${how} (${state})`, async ({
    browser,
  }) => {
    const { context, page } = await visited(browser, proxy.url);
    const title = `Two Devices ${state} ${how}`;
    proxy.rules = { "/api/library/items/": "lost", "/api/sync": "down" };
    await addBook(page, title, "Saved on this device");
    await editElsewhere(context, title, { location: "Shelf 9", notes: "desk" });

    if (state === "kept") {
      proxy.rules = {};
      await page.evaluate(() => window.dispatchEvent(new Event("online")));
      await unsent(page, 1).tap();
      await expect(page.getByText(/newer change/)).toBeVisible();
    }
    proxy.rules = how === "offline" ? { "": "down" } : { "/api/sync": "down" };
    await page.goto("/apps/library");
    await page.getByRole("button", { name: new RegExp(title) }).tap();
    if (how !== "offline")
      await expect(page.getByLabel("Location")).toHaveValue("Shelf 9");
    await page.getByLabel("Subtitle").fill("phone");
    await page.getByRole("button", { name: "Save" }).tap();
    await expect(page.getByRole("status").getByText(/Saved/)).toBeVisible();

    proxy.rules = {};
    await page.goto("/sync");
    if (how === "offline")
      await expect(page.getByText(/newer change/)).toBeVisible();
    else
      await expect(
        page.getByText("Everything is on the server."),
      ).toBeVisible();
    expect(await onServer(context, title)).toMatchObject({
      location: "Shelf 9",
      notes: "desk",
      subtitle: how === "offline" ? null : "phone",
    });
    await context.close();
  });

for (const state of ["waiting", "kept"])
  test(`an offline edit that lost is named on the Sync screen after a later edit online (${state})`, async ({
    browser,
  }) => {
    const { context, page } = await visited(browser, proxy.url);
    const title = `Offline Note ${state}`;
    const edit = async (label: string, value: string, saved: RegExp) => {
      await page.goto("/apps/library");
      await page.getByRole("button", { name: new RegExp(title) }).tap();
      await page.getByLabel(label).fill(value);
      await page.getByRole("button", { name: "Save" }).tap();
      await expect(page.getByRole("status").getByText(saved)).toBeVisible();
    };
    proxy.rules = { "/api/library/items/": "lost", "/api/sync": "down" };
    await addBook(page, title, "Saved on this device");
    await editElsewhere(context, title, { location: "Shelf 9" });

    proxy.rules = { "": "down" };
    await edit("Notes", "typed in the shop", /Saved on this device/);
    proxy.rules = state === "kept" ? {} : { "/api/sync": "down" };
    if (state === "kept") {
      await page.goto("/sync");
      await expect(page.getByText(/newer change/)).toBeVisible();
    }
    await edit("Lent to", "Bob", /^Saved$/);

    proxy.rules = {};
    await page.goto("/sync");
    await expect(page.getByText(title)).toBeVisible();
    await expect(page.getByText(/newer change/)).toBeVisible();
    expect(await onServer(context, title)).toMatchObject({
      location: "Shelf 9",
      lent_to: "Bob",
    });
    await context.close();
  });

test("after an outage, a server that takes 3 s to answer is not taken for a dead one", async ({
  browser,
}) => {
  test.setTimeout(120_000);
  const { context, page } = await visited(browser, proxy.url);
  const title = "Slow Iota";
  proxy.rules = { "/api": "hang" };
  await page.goto("/apps/library");
  await expect(page.getByText(/Offline answer/)).toBeVisible({
    timeout: 20_000,
  });
  // On the server, but not in this device's copy.
  const response = await context.request.put(
    `${BASE_URL}/api/library/items/${crypto.randomUUID()}`,
    {
      data: {
        kind: "book",
        status: "owned",
        title,
        creators: [],
        attrs: {},
        collection_ids: [],
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
      headers: { "X-Lifeboard-CSRF": "1" },
    },
  );
  expect(response.ok()).toBe(true);

  // No request but the list's own gets through, so nothing else shows that the server is back.
  proxy.delay = 3_000;
  proxy.rules = {
    "/api/auth": "down",
    "/api/sync": "down",
    "/api/library/changes": "down",
  };
  await expect(page.getByRole("button", { name: title })).toBeVisible({
    timeout: 60_000,
  });
  await expect(page.getByText(/Offline answer/)).toBeHidden();
  await context.close();
});

test("a server that takes requests and never answers: the app opens, the list answers, the book is sent later", async ({
  browser,
}) => {
  test.setTimeout(90_000);
  const { context, page } = await visited(browser, proxy.url);
  const title = "Hanging Zeta";
  // The app's request timeouts, five times as fast. Without one the request still never ends.
  await context.addInitScript(() => {
    const timeout = AbortSignal.timeout.bind(AbortSignal);
    AbortSignal.timeout = (ms) => timeout(ms / 5);
  });
  await addBook(page, "Known Book", "Saved");
  const pulled = page.waitForResponse(/\/api\/library\/changes/);
  await page.reload();
  await pulled;

  proxy.rules[""] = "hang";
  await startSaving(page, title);
  await expect(page.getByText(`Saved on this device: ${title}`)).toBeVisible({
    timeout: 15_000,
  });
  // Everything below waits on a timeout of the app's own: page, session, list, send.
  await page.goto("/apps/library", { waitUntil: "commit" });
  await expect(page.getByText(OFFLINE)).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole("button", { name: /Known Book/ })).toBeVisible({
    timeout: 10_000,
  });
  await expect(page.getByRole("button", { name: title })).toBeVisible();

  // Requests already taken stay unanswered; only the app's timeouts get past them.
  proxy.rules = { "/api/sync": "hang" };
  proxy.forwarded.length = 0;
  let hung = false;
  page.on("request", (r) => {
    hung ||= r.url().endsWith("/api/sync");
  });
  await expect.poll(() => hung, { timeout: 30_000 }).toBe(true);
  proxy.rules = {};
  await expect
    .poll(() => rowsOnServer(context, title), { timeout: 40_000 })
    .toBe(1);
  await context.close();
});

test("the app closed while a save waits: the book is there and is sent", async ({
  browser,
}) => {
  const { context, page } = await visited(browser, proxy.url);
  const title = "Pocketed Eta";
  proxy.rules = { "/api/library/items/": "hang" };
  const asked = page.waitForRequest(/\/api\/library\/items\/[^/]+$/);
  await startSaving(page, title);
  await asked;
  await page.close();

  // Opened again ten seconds later, when the first page can't be sending it any more.
  const again = await context.newPage();
  await again.addInitScript(() => {
    const now = Date.now.bind(Date);
    Date.now = () => now() + 10_000;
  });
  await again.goto("/");
  await expect.poll(() => rowsOnServer(context, title)).toBe(1);
  await expect(allSent(again)).toBeVisible();
  await context.close();
});

test("signed out while adding: the book waits for the sign-in", async ({
  browser,
}) => {
  const { context, page } = await visited(browser, proxy.url);
  proxy.rules = { "/api/library/items/": 401 };
  await startSaving(page, "Expired Theta");
  await expect(page).toHaveURL(/\/login/);
  await expect(page.getByText(/1 unsent change is kept/)).toBeVisible();
  await context.close();
});

test("signed out while syncing: the book stays and goes out after signing in again", async ({
  browser,
}) => {
  const { context, page } = await visited(browser, proxy.url);
  const title = "Signed Out Epsilon";
  proxy.rules[""] = "down";
  await addBook(page, title, "Saved on this device");

  proxy.rules = { "/api/sync": 401 };
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(page).toHaveURL(/\/login/);
  await expect(page.getByText(/1 unsent change is kept/)).toBeVisible();
  expect(await rowsOnServer(context, title)).toBe(0);

  // Opening the app again with a good session stands in for the passkey, which belongs to
  // BASE_URL; queue and sign-in together are tested in shell.test.tsx.
  proxy.rules = {};
  await page.goto("/");
  await expect.poll(() => rowsOnServer(context, title)).toBe(1);
  await expect(allSent(page)).toBeVisible();
  await context.close();
});

test("signing out leaves nothing on the device", async ({ browser }) => {
  const { context, page } = await visited(browser, proxy.url);
  // Not a real logout: the other tests share the session.
  proxy.rules = { "/api/auth/logout": 204 };
  await page.getByRole("link", { name: "Settings" }).tap();
  await page.getByRole("button", { name: "Log out" }).tap();
  await expect(page).toHaveURL(/\/login/);
  const left = await page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const open = indexedDB.open("lifeboard");
      open.onsuccess = () => resolve(open.result);
      open.onerror = () => reject(open.error);
    });
    const stores = [...db.objectStoreNames];
    const tx = db.transaction(stores);
    const counts = stores.map(
      (name) =>
        new Promise((resolve) => {
          const count = tx.objectStore(name).count();
          count.onsuccess = () => resolve(count.result);
        }),
    );
    return {
      rows: await Promise.all(counts),
      remembered: Object.keys(localStorage).filter((k) =>
        k.startsWith("lifeboard."),
      ),
      // What the worker keeps is the app itself, never an answer from the API.
      data: (
        await Promise.all(
          (
            await caches.keys()
          ).map(async (k) =>
            (await (await caches.open(k)).keys()).map((r) => r.url),
          ),
        )
      )
        .flat()
        .filter((url) => /^\/(api|mcp)\b/.test(new URL(url).pathname)),
    };
  });
  expect(left).toEqual({ rows: [0, 0, 0, 0], remembered: [], data: [] });
  await context.close();
});

test("an update: an open tab keeps working, offers a reload, and the new version opens offline", async ({
  browser,
}) => {
  const { context, page } = await visited(browser, proxy.url);
  const entry = () =>
    page.locator('script[type="module"]').first().getAttribute("src");
  const before = await entry();

  proxy.updated = true;
  await page.evaluate(async () => {
    await (await navigator.serviceWorker.ready).update();
  });
  await expect(page.getByText("A new version is ready")).toBeVisible();
  // Old files are dropped while the new worker activates, which may be after the notice.
  const worker = () =>
    page.evaluate(() => navigator.serviceWorker.controller?.state);
  await expect.poll(worker).toBe("activated");
  // This sheet was never opened, and its file is gone from the server.
  await page.getByRole("button", { name: /Ani Colle: Add$/ }).tap();
  await expect(
    page.getByRole("dialog").getByRole("button", { name: "No ISBN" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close" }).tap();

  await page.getByRole("button", { name: "Reload" }).tap();
  await expect.poll(entry).toMatch(/v2\.js$/);
  expect(await entry()).not.toBe(before);
  await expect(
    page.getByRole("button", { name: /Ani Colle: Add$/ }),
  ).toBeVisible();
  await expect(page.getByText("A new version is ready")).toHaveCount(0);

  proxy.rules[""] = "down";
  await page.reload();
  await expect(page.getByText(OFFLINE)).toBeVisible();
  expect(await entry()).toMatch(/v2\.js$/);
  await context.close();
});

test("an update that fails half way keeps the version that works", async ({
  browser,
}) => {
  const { context, page } = await visited(browser, proxy.url);
  const entry = () =>
    page.locator('script[type="module"]').first().getAttribute("src");
  const before = await entry();

  proxy.updated = true;
  proxy.rules = { "/icon-512.png": 500 };
  const state = await page.evaluate(async () => {
    const registration = await navigator.serviceWorker.ready;
    await registration.update();
    const worker = registration.installing;
    while (worker && !/installed|redundant|activat/.test(worker.state))
      await new Promise((done) =>
        worker.addEventListener("statechange", done, { once: true }),
      );
    return worker?.state;
  });
  expect(state).toBe("redundant");

  proxy.rules = { "": "down" };
  await page.reload();
  await expect(page.getByText(OFFLINE)).toBeVisible();
  expect(await entry()).toBe(before);
  await expect(
    page.getByRole("button", { name: /Ani Colle: Add$/ }),
  ).toBeVisible();
  await context.close();
});

// Chrome offers to install an app with a worker and a manifest it accepts. Headless Chromium
// doesn't say whether it would (it reports no problem for any page), so this checks the parts.
test("the manifest is one Chrome accepts, and its icons are what it says", async ({
  browser,
}) => {
  const { context, page } = await visited(browser);
  const cdp = await context.newCDPSession(page);
  const { url, errors, data } = await cdp.send("Page.getAppManifest");
  expect(url).toBe(`${BASE_URL}/manifest.webmanifest`);
  expect(errors).toEqual([]);
  const { icons, display } = JSON.parse(data ?? "");
  expect(display).toBe("standalone");
  const pngs = icons.filter((i: { type: string }) => i.type === "image/png");
  expect(pngs).toHaveLength(3);
  for (const { src, sizes } of pngs) {
    const real = await page.evaluate(async (src) => {
      const image = new Image();
      image.src = src;
      await image.decode();
      return `${image.naturalWidth}x${image.naturalHeight}`;
    }, src);
    expect(real).toBe(sizes);
  }
  await context.close();
});
