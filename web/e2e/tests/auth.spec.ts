import {
  type Browser,
  type BrowserContext,
  expect,
  type Page,
  test,
} from "@playwright/test";
import { issueSetupToken } from "../env";

// A browser context with its own Chromium virtual passkey authenticator.
async function passkeyContext(
  browser: Browser,
): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext();
  await context.credentials.install();
  return { context, page: await context.newPage() };
}

async function meStatus(page: Page): Promise<number> {
  return (await page.request.get("/api/auth/me")).status();
}

// Home with the apps loaded: the Library launcher is there and nothing offers Retry.
async function expectHome(page: Page) {
  await expect(page).toHaveURL("/");
  const apps = page.getByRole("region", { name: "Apps" });
  await expect(apps.getByRole("link", { name: /Ani Colle/ })).toBeVisible();
  await expect(page.getByText("Loading...")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
}

async function expectLogin(page: Page) {
  await expect(page).toHaveURL(/\/login(\?|$)/);
  await expect(page.getByText("Sign in to Life-Board")).toBeVisible();
}

async function register(page: Page, token: string) {
  await page.goto("/login");
  await page.getByLabel("Setup token").fill(token);
  await page.getByRole("button", { name: "Set up passkey" }).click();
}

async function signIn(page: Page) {
  await page.getByRole("button", { name: "Sign in with passkey" }).click();
}

test("anonymous requests are refused and pages redirect to login", async ({
  page,
  request,
}) => {
  expect((await request.get("/api/plugins")).status()).toBe(401);
  expect((await request.get("/api/summaries")).status()).toBe(401);
  expect((await request.get("/api/auth/me")).status()).toBe(401);
  // A public POST without the CSRF header: the CSRF check answers.
  expect((await request.post("/api/auth/logout")).status()).toBe(403);
  // A protected POST without a session: the session check answers first.
  expect((await request.post("/api/plugins")).status()).toBe(401);

  await page.goto("/apps/library");
  await expectLogin(page);
  expect(new URL(page.url()).searchParams.get("redirect")).toBe(
    "/apps/library",
  );
});

test("register, log out and sign in again with the passkey", async ({
  browser,
}) => {
  const { context, page } = await passkeyContext(browser);

  await register(page, issueSetupToken());
  await expectHome(page);
  expect(await context.credentials.get()).toHaveLength(1);
  expect(await meStatus(page)).toBe(200);

  await page
    .getByRole("navigation", { name: "Primary" })
    .getByRole("link", { name: "Settings" })
    .click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expectLogin(page);
  expect(await meStatus(page)).toBe(401);

  await signIn(page);
  await expectHome(page);
  expect(await meStatus(page)).toBe(200);
  await context.close();
});

test("a used setup token cannot register another passkey", async ({
  browser,
}) => {
  const token = issueSetupToken();
  const first = await passkeyContext(browser);
  await register(first.page, token);
  await expectHome(first.page);
  await first.context.close();

  const second = await passkeyContext(browser);
  const begin = await second.page.request.post("/api/auth/register/begin", {
    headers: { "X-Lifeboard-CSRF": "1" },
    data: { setupToken: token },
  });
  expect(begin.status()).toBe(403);

  await register(second.page, token);
  await expect(second.page.getByRole("alert")).toBeVisible();
  await expect(second.page).toHaveURL(/\/login/);
  expect(await meStatus(second.page)).toBe(401);
  await second.context.close();
});

test("a plain token signs out other sessions but keeps their passkeys", async ({
  browser,
}) => {
  const a = await passkeyContext(browser);
  await register(a.page, issueSetupToken());
  await expectHome(a.page);
  expect(await meStatus(a.page)).toBe(200);

  const b = await passkeyContext(browser);
  await register(b.page, issueSetupToken());
  await expectHome(b.page);

  // The session was revoked by B's registration...
  expect(await meStatus(a.page)).toBe(401);
  await a.page.reload();
  await expectLogin(a.page);

  // ...but A's passkey was kept: it signs in again.
  await signIn(a.page);
  await expectHome(a.page);
  expect(await meStatus(a.page)).toBe(200);

  await a.context.close();
  await b.context.close();
});

test("a reset token signs out other sessions and revokes other passkeys", async ({
  browser,
}) => {
  const a = await passkeyContext(browser);
  await register(a.page, issueSetupToken());
  await expectHome(a.page);

  const b = await passkeyContext(browser);
  await register(b.page, issueSetupToken({ reset: true }));
  await expectHome(b.page);

  // A's session was signed out by B's registration.
  expect(await meStatus(a.page)).toBe(401);
  await a.page.reload();
  await expectLogin(a.page);

  // A's passkey was deleted on the server; the authenticator still offers it.
  expect(await a.context.credentials.get()).toHaveLength(1);
  await signIn(a.page);
  await expect(a.page.getByRole("alert")).toBeVisible();
  await expect(a.page).toHaveURL(/\/login/);
  expect(await meStatus(a.page)).toBe(401);

  // B still signs in.
  await b.page.goto("/settings");
  await b.page.getByRole("button", { name: "Log out" }).click();
  await expectLogin(b.page);
  await signIn(b.page);
  await expectHome(b.page);
  expect(await meStatus(b.page)).toBe(200);

  await a.context.close();
  await b.context.close();
});
