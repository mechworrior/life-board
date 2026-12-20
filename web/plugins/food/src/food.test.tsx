// Food's sheet, page and tile against a small stand-in for the server, online and offline.
import "fake-indexeddb/auto";
import {
  addDays,
  clearOfflineData,
  dayAt,
  deviceOffset,
  enqueue,
  type FoodFavouriteOut,
  type FoodGoalOut,
  type FoodLog,
  type FoodMealOut,
  type FoodSettingsOut,
  isDay,
  isNewer,
  listQueue,
  readCopy,
  type Summary,
  sendQueue,
} from "@lifeboard/api-client";
import {
  onlineManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { pullLog } from "./api";
import LogMealSheet from "./LogMealSheet";
import { goalOn, parseKcal, slotAt } from "./lib";
import Page from "./Page";
import { Tile } from "./Tile";

// Sunday evening by this device's clock, whatever its time zone.
const EVENING = new Date(2026, 11, 20, 20, 30);
const SUNDAY = "2026-12-20";
const T0 = "2026-01-01T00:00:00.000Z";

const at = (time: Date) => vi.setSystemTime(time);

// ---- the stand-in server ----

function fakeServer() {
  const server = {
    online: true,
    loseAnswers: false, // takes a write, but the device never hears of it
    failing: "", // writes to these rows end in a 500
    held: undefined as Promise<void> | undefined, // answers wait for this
    holds: "", // which: "PUT" or "GET"
    meals: new Map<string, FoodMealOut>(),
    favourites: new Map<string, FoodFavouriteOut>(),
    goals: new Map<string, FoodGoalOut>(),
    settings: null as FoodSettingsOut | null,
    puts: [] as { path: string; body: Record<string, unknown> }[],
  };
  const tables = server as unknown as Record<string, Map<string, object>>;
  const put = (kind: string, id: string, body: { updated_at: string }) => {
    const old = tables[kind].get(id) as { updated_at: string } | undefined;
    if (old && !isNewer(body.updated_at, old.updated_at))
      return old.updated_at === body.updated_at;
    tables[kind].set(id, { name: null, deleted_at: null, ...body, id });
    return true;
  };
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const request = input as Request;
    if (!server.online) throw new TypeError("Failed to fetch");
    const url = new URL(request.url);
    const [kind, id] = url.pathname.split("/").slice(3);
    if (request.method === server.holds) await server.held;
    if (kind === "log") {
      const start = url.searchParams.get("start") ?? "";
      const end = url.searchParams.get("end") ?? "";
      return Response.json({
        start,
        end,
        meals: [...server.meals.values()].filter(
          (m) => !m.deleted_at && m.day >= start && m.day <= end,
        ),
        favourites: [...server.favourites.values()].filter(
          (f) => !f.deleted_at,
        ),
        goals: [...server.goals.values()],
        settings: server.settings,
      });
    }
    if (url.pathname === "/api/sync") {
      const { operations } = await request.json();
      return Response.json({
        results: operations.map(
          (o: { kind: string; id: string; body: { updated_at: string } }) => ({
            status: put(o.kind, o.id, o.body) ? "applied" : "kept",
          }),
        ),
      });
    }
    if (request.method === "PUT") {
      const body = await request.json();
      server.puts.push({ path: url.pathname, body });
      if (kind === server.failing) return Response.json({}, { status: 500 });
      if (kind === "settings") {
        const old = server.settings;
        if (!old || isNewer(body.updated_at, old.updated_at))
          server.settings = body;
      } else put(kind, id, body);
      if (server.loseAnswers) throw new TypeError("Failed to fetch");
      return Response.json(kind === "settings" ? body : tables[kind].get(id));
    }
    const row = tables[kind]?.get(id);
    return Response.json(row ?? {}, { status: row ? 200 : 404 });
  }) as unknown as typeof fetch;
  return server;
}

let server: ReturnType<typeof fakeServer>;

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  at(EVENING);
  await clearOfflineData();
  server = fakeServer();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function show(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
  // What the shell does when the queue changes.
  const refetch = () => void client.invalidateQueries();
  window.addEventListener("lifeboard:queue", refetch);
  return client;
}

const meal = (over: Partial<FoodMealOut> = {}): FoodMealOut => ({
  id: crypto.randomUUID(),
  day: SUNDAY,
  slot: "lunch",
  name: "Curry",
  kcal: 800,
  created_at: T0,
  updated_at: T0,
  deleted_at: null,
  ...over,
});
/** Holds back the answers to one method until the returned function is called. */
function hold(method: "PUT" | "GET") {
  let release = () => {};
  server.held = new Promise((resolve) => {
    release = resolve;
  });
  server.holds = method;
  return () => act(async () => release());
}
const tick = () =>
  act(() => void document.dispatchEvent(new Event("visibilitychange")));
function onServer(...meals: FoodMealOut[]) {
  for (const m of meals) server.meals.set(m.id, m);
}
const favourite = (name: string, kcal: number) => {
  const { id, created_at, updated_at, deleted_at } = meal();
  server.favourites.set(id, {
    id,
    name,
    kcal,
    created_at,
    updated_at,
    deleted_at,
  });
};
const goal = (from_day: string, kcal: number | null, updated_at = T0) => ({
  id: crypto.randomUUID(),
  from_day,
  kcal,
  updated_at,
});
const settings = (over: Partial<FoodSettingsOut> = {}) => ({
  dinner_from: "20:00",
  utc_offset_minutes: deviceOffset(),
  updated_at: T0,
  ...over,
});

// The page has a region called Day too.
const field = (label: string | RegExp) =>
  screen.getByLabelText(label, { selector: "input, select" });
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(field(label), { target: { value } });
const click = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const day = () => screen.getByRole("region", { name: "Day" });

async function showPage() {
  const client = show(<Page />);
  await within(await screen.findByRole("region", { name: "Day" })).findByText(
    /\d kcal$|not in the copy/,
    { selector: "p" },
  );
  return client;
}

// The settings form on the page has a Save too.
const saveRow = () =>
  fireEvent.click(within(day()).getByRole("button", { name: "Save" }));

// ---- lib ----

it.each([
  [0, "dinner"],
  [3, "dinner"],
  [4, "breakfast"],
  [10, "breakfast"],
  [11, "lunch"],
  [15, "lunch"],
  [16, "dinner"],
  [23, "dinner"],
])("at %i o'clock it offers %s", (hour, slot) => {
  expect(slotAt(new Date(2026, 11, 20, hour, 59))).toBe(slot);
});

it("reads kcal as people type them, and refuses the rest", () => {
  for (const [text, kcal] of [
    ["650", 650],
    [" 1,450 ", 1450],
    ["６５０", 650],
    ["0", 0],
    ["20000", 20_000],
  ] as const)
    expect(parseKcal(text)).toBe(kcal);
  for (const text of ["", "-1", "1.5", "20001", "9".repeat(400), "1e3", "abc"])
    expect(parseKcal(text)).toBeUndefined();
});

it("takes a day up to tomorrow", () => {
  expect(isDay("2026-12-21", SUNDAY)).toBe(true);
  for (const bad of ["2026-12-22", "0206-12-20", "", "20226-01-01"])
    expect(isDay(bad, SUNDAY)).toBe(false);
});

it("a day keeps the goal that had started by then", () => {
  const goals = [
    goal("2026-12-20", 1800, "2026-12-20T02:00:00Z"),
    goal("2026-12-01", 2000),
    goal("2026-12-20", 1900, "2026-12-20T01:00:00Z"),
    goal("2026-12-21", null),
  ];
  expect(
    ["2026-11-30", "2026-12-19", "2026-12-20", "2026-12-22"].map((d) =>
      goalOn(goals, d),
    ),
  ).toEqual([null, 2000, 1800, null]);
});

// ---- the sheet ----

it("logs a favourite with the meal type and day of the clock", async () => {
  favourite("Ramen", 650);
  show(<LogMealSheet />);
  expect(screen.getByLabelText("Meal")).toHaveValue("dinner");
  expect(screen.getByLabelText("Day")).toHaveValue(SUNDAY);
  fireEvent.click(await screen.findByRole("button", { name: /Ramen/ }));
  expect(screen.getByRole("button", { name: /Ramen/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  click("Save");
  const done = await screen.findByRole("status");
  expect(done).toHaveTextContent(
    "Saved: Dinner: Ramen, 650 kcal, Sunday 20 December",
  );
  expect(done).toHaveFocus();
  expect([...server.meals.values()]).toMatchObject([
    { day: SUNDAY, slot: "dinner", name: "Ramen", kcal: 650 },
  ]);
  expect(await listQueue()).toEqual([]);
});

it("after midnight it still offers the evening before", () => {
  at(new Date(2026, 11, 21, 0, 30));
  show(<LogMealSheet />);
  expect(screen.getByLabelText("Meal")).toHaveValue("dinner");
  expect(screen.getByLabelText("Day")).toHaveValue(SUNDAY);
});

it("a form left open overnight follows the clock, but not what was chosen", () => {
  show(<LogMealSheet />);
  type("Meal", "snack");
  at(new Date(2026, 11, 21, 7, 0));
  act(() => void document.dispatchEvent(new Event("visibilitychange")));
  expect(screen.getByLabelText("Day")).toHaveValue("2026-12-21");
  expect(screen.getByLabelText("Meal")).toHaveValue("snack");
});

it.each([true, false])(
  "a double tap saves one meal (online: %s)",
  async (online) => {
    server.online = online;
    show(<LogMealSheet />);
    type("kcal", "500");
    const save = screen.getByRole("button", { name: "Save" });
    act(() => {
      // Both before React can disable the button.
      fireEvent.click(save);
      fireEvent.click(save);
    });
    expect(await screen.findByRole("status")).toHaveTextContent(
      online ? /^Saved:/ : /^Saved on this device:/,
    );
    expect(server.puts).toHaveLength(online ? 1 : 0);
    expect(await listQueue()).toHaveLength(online ? 0 : 1);
  },
);

it("a retry after a failed save is the same meal; the next one is another", async () => {
  show(<LogMealSheet />);
  const real = globalThis.fetch;
  // The server takes the meal, but the answer is an error.
  globalThis.fetch = (async (input: Request) => {
    const answer = await real(input);
    return input.method === "PUT" ? Response.json({}, { status: 500 }) : answer;
  }) as typeof fetch;
  type("kcal", "500");
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not save.");
  expect(await listQueue()).toEqual([]);
  expect(server.meals.size).toBe(1);
  server.loseAnswers = true;
  globalThis.fetch = real;
  click("Save");
  await screen.findByText(/^Saved on this device/);
  const [waiting] = await listQueue();
  expect([...server.meals.keys()]).toEqual([waiting.id]);
  server.loseAnswers = false;
  await sendQueue();
  click("Log another");
  expect(screen.getByRole("form", { name: "Log meal" })).toHaveFocus();
  type("kcal", "300");
  click("Save");
  await screen.findByText(/^Saved: Dinner, 300 kcal/);
  expect(server.meals.size).toBe(2);
});

it("refuses what is not a meal, before anything is sent", async () => {
  show(<LogMealSheet />);
  click("Save");
  expect(screen.getByRole("alert")).toHaveTextContent("whole number");
  type("kcal", "500");
  type("Day", "2026-12-25");
  click("Save");
  expect(screen.getByRole("alert")).toHaveTextContent("up to tomorrow");
  type("Day", SUNDAY);
  fireEvent.click(screen.getByLabelText("Save as favourite"));
  click("Save");
  expect(screen.getByRole("alert")).toHaveTextContent("needs a name");
  expect(server.puts).toEqual([]);
});

it("saves a favourite along with the meal, offline too", async () => {
  server.online = false;
  show(<LogMealSheet />);
  type("kcal", "650");
  type(/Name/, "Ramen");
  fireEvent.click(screen.getByLabelText("Save as favourite"));
  click("Save");
  await screen.findByText(/^Saved on this device/);
  expect((await listQueue()).map((e) => [e.kind, e.label])).toEqual([
    ["meals", "Dinner: Ramen, 650 kcal"],
    ["favourites", "Favourite: Ramen"],
  ]);
  click("Log another");
  expect(await screen.findByRole("button", { name: /Ramen/ })).toBeVisible();
});

it("No dinner today saves a dinner of 0 kcal", async () => {
  show(<LogMealSheet />);
  type("Meal", "lunch");
  click("No dinner today");
  await screen.findByText(/^Saved: Dinner: Skipped, 0 kcal/);
  expect([...server.meals.values()]).toMatchObject([
    { day: SUNDAY, slot: "dinner", name: "Skipped", kcal: 0 },
  ]);
});

// ---- the page ----

it("shows the day against its goal, the last 7 days, and other days", async () => {
  server.settings = settings();
  const old = goal("2026-12-01", 2000);
  const fresh = goal(SUNDAY, 1800, "2026-12-20T01:00:00Z");
  server.goals.set(old.id, old).set(fresh.id, fresh);
  onServer(
    meal({ slot: "dinner", name: "Ramen", kcal: 650 }),
    meal(),
    meal({ day: "2026-12-19", name: "Pizza", kcal: 1200 }),
    meal({ day: "2026-11-30", name: "Old soup", kcal: 100 }),
  );
  await showPage();
  expect(await within(day()).findByText("1,450 of 1,800 kcal")).toBeVisible();
  const rows = within(day()).getAllByRole("listitem");
  expect(rows.map((r) => r.textContent)).toEqual([
    "LunchCurry800 kcal",
    "DinnerRamen650 kcal",
  ]);
  const week = screen.getByRole("region", { name: "Last 7 days" });
  expect(within(week).getAllByRole("button")).toHaveLength(7);

  click("Previous day");
  expect(within(day()).getByText("1,200 of 2,000 kcal")).toBeVisible();
  expect(within(day()).getByRole("heading")).toHaveTextContent(
    "Saturday 19 December",
  );
  for (let i = 0; i < 19; i++) click("Previous day");
  expect(await within(day()).findByText("Old soup")).toBeVisible();
  click("Today");
  click("Next day");
  expect(screen.getByRole("button", { name: "Next day" })).toBeDisabled();
});

it("the first visit asks for a goal and the reminder time", async () => {
  await showPage();
  await screen.findByRole("region", { name: "Set up" });
  expect(screen.getByLabelText(/log dinner from/)).toHaveValue("20:00");
  type("Daily goal in kcal", "2000");
  type(/log dinner from/, "09:00");
  click("Save");
  expect(screen.getByRole("alert")).toHaveTextContent("16:00 to 23:59");
  type(/log dinner from/, "21:00");
  click("Save");
  await screen.findByRole("region", { name: "Settings" });
  expect(screen.queryByRole("region", { name: "Set up" })).toBeNull();
  expect(server.settings).toMatchObject({
    dinner_from: "21:00",
    utc_offset_minutes: deviceOffset(),
  });
  expect([...server.goals.values()]).toMatchObject([
    { from_day: SUNDAY, kcal: 2000 },
  ]);
});

it("a new goal counts from today, also after one with a later clock", async () => {
  server.settings = settings({ updated_at: "2026-12-20T00:00:00Z" });
  const ahead = goal(SUNDAY, 1500, "2026-12-27T00:00:00.000Z");
  server.goals.set(ahead.id, ahead);
  await showPage();
  await screen.findByRole("region", { name: "Settings" });
  type("Daily goal in kcal", "");
  click("Save");
  expect(await screen.findByText("Saved")).toBeVisible();
  expect(goalOn([...server.goals.values()], SUNDAY)).toBeNull();
  expect(goalOn([...server.goals.values()], "2026-12-19")).toBeNull();
  // The settings did not change, so they were not sent.
  expect(server.puts.map((p) => p.path.split("/")[3])).toEqual(["goals"]);
});

it("says when reminders go by another clock, and switches only when asked", async () => {
  const other = deviceOffset() === 540 ? 60 : 540;
  server.settings = settings({ utc_offset_minutes: other });
  await showPage();
  expect(
    await screen.findByText(new RegExp(`^Reminders use UTC\\+${other / 60},`)),
  ).toBeVisible();
  expect(server.puts).toEqual([]);
  server.settings = settings({ utc_offset_minutes: other, dinner_from: null });
  click("Use this device's time");
  await waitFor(() =>
    expect(screen.queryByText(/^Reminders use/)).not.toBeInTheDocument(),
  );
  expect(within(day()).getByRole("heading")).toHaveFocus();
  // A change made on another device in the meantime stays.
  expect(server.settings).toMatchObject({
    dinner_from: null,
    utc_offset_minutes: deviceOffset(),
  });
});

it("corrects a saved meal and keeps what another device changed", async () => {
  server.settings = settings();
  const curry = meal();
  onServer(curry);
  await showPage();
  fireEvent.click(await within(day()).findByRole("button", { name: /Curry/ }));
  onServer({
    ...curry,
    name: "Green curry",
    updated_at: EVENING.toISOString(),
  });
  expect(screen.getByRole("form", { name: "Change Curry" })).toHaveFocus();
  type("kcal", "900");
  saveRow();
  const row = await within(day()).findByRole("button", { name: /Green curry/ });
  expect(row).toHaveTextContent("900 kcal");
  expect(row).toHaveFocus();
  expect(server.meals.get(curry.id)).toMatchObject({
    name: "Green curry",
    kcal: 900,
  });
});

// ---- offline ----

async function logOffline(name: string, kcal: string) {
  server.online = false;
  show(<LogMealSheet />);
  type("kcal", kcal);
  type(/Name/, name);
  click("Save");
  await screen.findByText(/^Saved on this device/);
  cleanup();
}

it("a waiting meal can be corrected and is sent once, as corrected", async () => {
  await logOffline("Ramen", "650");
  await showPage();
  fireEvent.click(await within(day()).findByRole("button", { name: /Ramen/ }));
  type("kcal", "700");
  saveRow();
  const row = await within(day()).findByRole("button", { name: /Ramen/ });
  await waitFor(() => expect(row).toHaveTextContent("Waiting to send700 kcal"));
  server.online = true;
  await act(sendQueue);
  expect([...server.meals.values()]).toMatchObject([
    { name: "Ramen", kcal: 700 },
  ]);
});

it("a waiting meal can be deleted, also when the server has had it", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  server.loseAnswers = true;
  show(<LogMealSheet />);
  type("kcal", "650");
  click("Save");
  await screen.findByText(/^Saved on this device/);
  cleanup();
  expect(server.meals.size).toBe(1);
  server.online = false;
  await showPage();
  fireEvent.click(await within(day()).findByRole("button", { name: /Dinner/ }));
  click("Delete");
  await waitFor(() => expect(within(day()).queryByRole("listitem")).toBeNull());
  server.online = true;
  await act(sendQueue);
  const [stored] = server.meals.values();
  expect(stored.deleted_at).not.toBeNull();
});

it("offline a saved meal is read only, and says why", async () => {
  server.settings = settings();
  onServer(meal());
  await pullLog();
  server.online = false;
  await showPage();
  expect(await screen.findByText(/copy on this device/)).toBeVisible();
  click(/Curry/);
  expect(screen.getByLabelText("kcal")).toBeDisabled();
  expect(screen.getByText(/needs a connection/, { selector: "form p" }));
  const form = screen.getByRole("form", { name: "Change Curry" });
  expect(within(form).getAllByRole("button")).toHaveLength(1);
});

it("an old copy never shows its day as today, nor a day it lacks as empty", async () => {
  server.settings = settings();
  onServer(meal());
  await pullLog(); // on Sunday, up to Monday
  server.online = false;
  at(new Date(2026, 11, 21, 4, 0));
  await showPage();
  expect(await within(day()).findByText("No meals logged.")).toBeVisible();
  expect(screen.queryByText("Curry")).toBeNull();
  cleanup();
  at(new Date(2026, 11, 22, 4, 0));
  await logOffline("Toast", "200");
  await showPage();
  expect(await within(day()).findByText(/not in the copy/)).toBeVisible();
  expect(within(day()).getByText("Toast")).toBeVisible();
  expect(screen.getByRole("button", { name: "TodayNo data" })).toBeVisible();
});

it("the copy holds the last 14 days and tomorrow, and forgets older ones", async () => {
  onServer(meal({ day: "2026-12-07", name: "First" }));
  onServer(meal({ day: "2026-12-06", name: "Too old" }));
  await pullLog();
  server.online = false;
  await showPage();
  await within(day()).findByText("0 kcal");
  for (let i = 0; i < 13; i++) click("Previous day");
  expect(await within(day()).findByText("First")).toBeVisible();
  click("Previous day");
  expect(await within(day()).findByText(/not in the copy/)).toBeVisible();
});

// ---- the tile ----

const summary = (today: string, kcal: number, reminder = true): Summary => ({
  metrics: {
    today,
    days: [-1, 0, 1].map((n) => ({
      day: addDays(today, n),
      kcal: n === 0 ? kcal : 0,
      goal_kcal: 2000,
      meals: 1,
    })),
  },
  attention: reminder
    ? [
        {
          id: `food-dinner-${today}`,
          title: "Log dinner",
          action: "quick",
          quick_action: "log-meal",
        },
      ]
    : [],
});

const waitingMeal = (over: Partial<FoodMealOut>) => {
  const { id, ...body } = meal({ updated_at: EVENING.toISOString(), ...over });
  return enqueue({ plugin: "food", kind: "meals", id, body, label: "x" });
};

it("the tile shows today, the reminder, and what waits on a line of its own", async () => {
  await waitingMeal({ kcal: 650 });
  await waitingMeal({ kcal: 300, day: "2026-12-19" });
  await waitingMeal({ kcal: 400, deleted_at: T0 });
  show(<Tile summary={summary(SUNDAY, 1450)} />);
  expect(screen.getByText("1,450 of 2,000 kcal")).toBeVisible();
  expect(screen.getByText("Log dinner")).toBeVisible();
  expect(
    await screen.findByText("+650 kcal waiting on this phone"),
  ).toBeVisible();
});

it("a dinner waiting here takes the reminder off this phone's tile", async () => {
  await waitingMeal({ kcal: 0, slot: "dinner" });
  show(<Tile summary={summary(SUNDAY, 1450)} />);
  expect(await screen.findByText("A meal waiting on this phone")).toBeVisible();
  expect(screen.queryByText("Log dinner")).toBeNull();
});

it("an old summary never passes yesterday off as today", () => {
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <Tile summary={summary("2026-12-19", 1450)} />
    </QueryClientProvider>,
  );
  expect(container).toHaveTextContent(/^0 of 2,000 kcal$/);
  cleanup();
  show(<Tile summary={summary("2026-12-18", 1450)} />);
  expect(screen.getByText("No data for today.")).toBeVisible();
});

it("an open tile moves on to the next day at 04:00", () => {
  at(new Date(2026, 11, 21, 3, 59));
  expect(dayAt()).toBe(SUNDAY);
  show(<Tile summary={summary(SUNDAY, 1450)} />);
  expect(screen.getByText("1,450 of 2,000 kcal")).toBeVisible();
  at(new Date(2026, 11, 21, 4, 0));
  act(() => void document.dispatchEvent(new Event("visibilitychange")));
  expect(screen.getByText("0 of 2,000 kcal")).toBeVisible();
});

it("a tile without the expected metrics says so", () => {
  show(<Tile summary={{ metrics: { days: [null, "x"] }, attention: [] }} />);
  expect(screen.getByText("No data for today.")).toBeVisible();
});

// ---- what another device changed ----

const settingsForm = () => screen.getByRole("region", { name: "Settings" });
const saveSettings = async () => {
  fireEvent.click(within(settingsForm()).getByRole("button", { name: "Save" }));
  expect(await within(settingsForm()).findByText("Saved")).toBeVisible();
};
const GOAL = "Daily goal in kcal";
const DINNER = /log dinner from/;
const goalToday = () => goalOn([...server.goals.values()], SUNDAY);
const minutesLater = (n: number) =>
  new Date(EVENING.getTime() + n * 60_000).toISOString();
const addGoal = (kcal: number, updated_at = T0) => {
  const row = goal(SUNDAY, kcal, updated_at);
  server.goals.set(row.id, row);
};

it("a goal and a time saved here are not sent again over another device's", async () => {
  server.settings = settings();
  addGoal(2000);
  const client = await showPage();
  type(GOAL, "2100");
  await saveSettings();
  expect(goalToday()).toBe(2100);

  addGoal(1700, minutesLater(1)); // on the phone
  at(new Date(minutesLater(2)));
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(screen.getByLabelText(GOAL)).toHaveValue("1700"));
  type(DINNER, "21:00");
  await saveSettings();
  expect(goalToday()).toBe(1700);

  server.settings = settings({
    dinner_from: "22:00",
    updated_at: minutesLater(3),
  });
  at(new Date(minutesLater(4)));
  await act(() => client.invalidateQueries());
  await waitFor(() =>
    expect(screen.getByLabelText(DINNER)).toHaveValue("22:00"),
  );
  type(GOAL, "1800");
  await saveSettings();
  expect(goalToday()).toBe(1800);
  expect(server.settings?.dinner_from).toBe("22:00");
});

it("after a save the new goal shows at once, not the old one until the next answer", async () => {
  server.settings = settings();
  addGoal(2000);
  await showPage();
  type(GOAL, "2100");
  const release = hold("PUT");
  fireEvent.click(within(settingsForm()).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(server.puts).toHaveLength(0));
  const input = screen.getByLabelText(GOAL);
  const shown: (string | null)[] = [];
  new MutationObserver(() => shown.push(input.getAttribute("value"))).observe(
    input,
    { attributeFilter: ["value"] },
  );
  await release();
  const answer = hold("GET");
  expect(await within(settingsForm()).findByText("Saved")).toBeVisible();
  expect(screen.getByLabelText(GOAL)).toHaveValue("2100");
  expect(within(day()).getByText("0 of 2,100 kcal")).toBeVisible();
  await answer();
  expect(shown).not.toContain("2000"); // not for a moment either
});

it("keeps what was typed while a save ran, and after one that failed", async () => {
  server.settings = settings();
  addGoal(2000);
  await showPage();
  const save = () =>
    within(settingsForm()).getByRole("button", { name: "Save" });
  server.failing = "goals";
  type(GOAL, "2100");
  fireEvent.click(save());
  expect(await screen.findByText("Could not save. Try again.")).toBeVisible();
  expect(screen.getByLabelText(GOAL)).toHaveValue("2100");

  server.failing = "";
  type(DINNER, "21:00");
  const release = hold("PUT");
  fireEvent.click(save());
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
  type(GOAL, "2150");
  await release();
  await waitFor(() => expect(server.settings?.dinner_from).toBe("21:00"));
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
  expect(goalToday()).toBe(2100);
  expect(screen.getByLabelText(GOAL)).toHaveValue("2150");
  expect(screen.queryByText("Saved")).toBeNull();
  await saveSettings();
  expect(goalToday()).toBe(2150);
  // Each saved goal is a row of its own, so the earlier ones stay as they were.
  expect(server.goals.size).toBe(3);
});

it("settings saved with a slow clock still count", async () => {
  server.settings = settings({ updated_at: minutesLater(60) });
  await showPage();
  type(DINNER, "21:00");
  await saveSettings();
  expect(server.settings.dinner_from).toBe("21:00");
});

it("says when another device changed a meal during the save", async () => {
  server.settings = settings();
  const curry = meal();
  onServer(curry);
  await showPage();
  fireEvent.click(await within(day()).findByRole("button", { name: /Curry/ }));
  type("kcal", "900");
  const release = hold("PUT");
  saveRow();
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
  onServer({ ...curry, kcal: 700, updated_at: minutesLater(5) });
  await release();
  expect(
    await screen.findByText(/^Another device changed it just now/),
  ).toBeVisible();
  expect(server.meals.get(curry.id)?.kcal).toBe(700);
});

// ---- the copy after a save with a connection ----

const copied = async () => (await readCopy<FoodLog>("food/log")).rows[0];

it("a meal and a favourite saved online are in the copy, and the form does not wait for it", async () => {
  await pullLog();
  show(<LogMealSheet />);
  const release = hold("GET");
  type("kcal", "640");
  type(/Name/, "Soba");
  fireEvent.click(screen.getByLabelText("Save as favourite"));
  click("Save");
  expect(await screen.findByText(/^Saved: Dinner: Soba/)).toBeVisible();
  expect((await copied()).meals).toEqual([]);
  await release();
  await waitFor(async () =>
    expect(await copied()).toMatchObject({
      meals: [{ name: "Soba" }],
      favourites: [{ name: "Soba" }],
    }),
  );
  cleanup();
  server.online = false;
  await showPage();
  expect(within(day()).getByRole("button", { name: /Soba/ })).toBeVisible();
});

it("a correction, a new goal and settings saved online are in the copy", async () => {
  server.settings = settings();
  onServer(meal());
  await pullLog();
  await showPage();
  fireEvent.click(within(day()).getByRole("button", { name: /Curry/ }));
  type("kcal", "900");
  saveRow();
  await waitFor(async () => expect((await copied()).meals[0].kcal).toBe(900));
  type(GOAL, "2000");
  await saveSettings();
  await waitFor(async () => expect((await copied()).goals).toHaveLength(1));
  type(DINNER, "21:00");
  await saveSettings();
  await waitFor(async () =>
    expect((await copied()).settings?.dinner_from).toBe("21:00"),
  );
});

it("a page opened offline asks the server again once there is a connection", async () => {
  server.settings = settings();
  await pullLog();
  server.online = false;
  onlineManager.setOnline(false);
  await showPage();
  expect(await screen.findByText(/copy on this device/)).toBeVisible();
  onServer(meal({ name: "From the desktop" }));
  server.online = true;
  act(() => onlineManager.setOnline(true));
  expect(await within(day()).findByText("From the desktop")).toBeVisible();
  expect(screen.queryByText(/copy on this device/)).toBeNull();
});

// ---- 04:00 with the page open ----

const NIGHT = new Date(2026, 11, 21, 3, 59);
const MORNING = new Date(2026, 11, 21, 4, 0);
const MONDAY = "2026-12-21";

it.each([
  ["follows the clock", undefined, MONDAY],
  ["stays when it was chosen", "2026-12-19", "2026-12-19"],
])(
  "at 04:00 a meal being typed is kept; its day %s",
  async (_, chosen, then) => {
    at(NIGHT);
    server.settings = settings();
    onServer(meal());
    await showPage();
    click("Log meal");
    type("kcal", "321");
    if (chosen) type("Day", chosen);
    type(GOAL, "1900");
    const release = hold("GET");
    at(MORNING);
    tick();
    expect(within(day()).getByRole("heading")).toHaveTextContent("Monday 21");
    // The new week has not been loaded, and Sunday's meal is not shown as Monday's.
    expect(within(day()).queryByText("Curry")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Sun 20 Dec800 kcal" }),
    ).toBeVisible();
    expect(screen.getByLabelText("kcal")).toHaveValue("321");
    expect(field("Day")).toHaveValue(then);
    expect(screen.getByLabelText(GOAL)).toHaveValue("1900");
    await release();
    fireEvent.click(
      within(screen.getByRole("form", { name: "Log meal" })).getByRole(
        "button",
        {
          name: "Save",
        },
      ),
    );
    await screen.findByText(/^Saved: /);
    expect([...server.meals.values()].at(-1)).toMatchObject({
      kcal: 321,
      day: then,
    });
  },
);

it.each([1, 9])(
  "at 04:00 a meal being corrected stays, with its day (%i days later)",
  async (later) => {
    at(NIGHT);
    server.settings = settings();
    const next = goal(MONDAY, 1700);
    server.goals.set(next.id, next);
    const curry = meal();
    onServer(curry);
    await showPage();
    fireEvent.click(within(day()).getByRole("button", { name: /Curry/ }));
    type("kcal", "900");
    const real = globalThis.fetch;
    globalThis.fetch = (async (input: Request) =>
      input.url.includes("/log?")
        ? Response.json({}, { status: 500 })
        : real(input)) as typeof fetch;
    at(new Date(2026, 11, 20 + later, 4, 0));
    tick();
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    const heading = within(day()).getByRole("heading");
    expect(heading).toHaveTextContent(/^Sunday 20 December$/);
    expect(
      screen.getByRole("button", { name: "Sun 20 Dec800 kcal" }),
    ).toBeVisible();
    expect(field("kcal")).toHaveValue("900");
    expect(field(GOAL)).toHaveValue("1700"); // the new day's
    globalThis.fetch = real;
    saveRow();
    await waitFor(() => expect(heading).toHaveTextContent(/^Today, /));
    expect(await within(day()).findByText("No meals logged.")).toBeVisible();
    expect(heading).toHaveFocus();
    expect(server.meals.get(curry.id)).toMatchObject({
      day: SUNDAY,
      kcal: 900,
    });
  },
);

it("Today, chosen while an edit holds the page on the day before, follows the clock", async () => {
  at(NIGHT);
  server.settings = settings();
  onServer(meal());
  await showPage();
  fireEvent.click(within(day()).getByRole("button", { name: /Curry/ }));
  at(MORNING);
  tick();
  click("Today");
  const heading = within(day()).getByRole("heading");
  expect(heading).toHaveTextContent("Today, Monday 21 December");
  at(new Date(2026, 11, 22, 4, 0));
  tick();
  expect(heading).toHaveTextContent("Today, Tuesday 22 December");
});

it("a save that runs at 04:00 is still confirmed, also when the new week fails", async () => {
  at(NIGHT);
  await showPage();
  click("Log meal");
  type("kcal", "321");
  const release = hold("PUT");
  fireEvent.click(
    within(screen.getByRole("form", { name: "Log meal" })).getByRole("button", {
      name: "Save",
    }),
  );
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
  const real = globalThis.fetch;
  globalThis.fetch = (async (input: Request) =>
    input.url.includes("/log?")
      ? Response.json({}, { status: 500 })
      : real(input)) as typeof fetch;
  at(MORNING);
  tick();
  expect(await screen.findByText(/^Could not load this page/)).toBeVisible();
  await release();
  expect(await screen.findByText(/^Saved: /)).toHaveTextContent(
    "Dinner, 321 kcal, Sunday 20 December",
  );
});

it("after days asleep the page does not take the old week for the new one", async () => {
  onServer(meal());
  await showPage();
  const release = hold("GET");
  at(new Date(2026, 11, 28, 9, 0));
  tick();
  expect(within(day()).getByText("Loading...")).toBeVisible();
  expect(within(day()).queryByText(/kcal|copy/)).toBeNull();
  await release();
  expect(await within(day()).findByText("No meals logged.")).toBeVisible();
});

// ---- other days, refused meals, deleting ----

it("logging while another day is shown uses that day, without No dinner today", async () => {
  await showPage();
  click("Log meal");
  expect(screen.getByRole("button", { name: "No dinner today" })).toBeVisible();
  click("Previous day");
  click("Log meal");
  expect(screen.queryByRole("button", { name: "No dinner today" })).toBeNull();
  type("kcal", "500");
  saveRow();
  expect(await screen.findByText(/^Saved: /)).toHaveTextContent("19 December");
  expect([...server.meals.values()]).toMatchObject([{ day: "2026-12-19" }]);
});

it("says when only the favourite could not be saved", async () => {
  server.failing = "favourites";
  show(<LogMealSheet />);
  type("kcal", "500");
  type(/Name/, "Ramen");
  fireEvent.click(screen.getByLabelText("Save as favourite"));
  click("Save");
  await screen.findByText(/^Saved: /);
  expect(screen.getByRole("alert")).toHaveTextContent(
    "The favourite could not be saved.",
  );
  expect(server.meals.size).toBe(1);
});

it("a waiting meal counts and says so; a refused one is listed but not counted", async () => {
  server.settings = settings();
  onServer(meal());
  await pullLog();
  server.online = false;
  await waitingMeal({ name: "Ramen", kcal: 650 });
  const page = await showPage();
  expect(within(day()).getByText("1,450 kcal")).toBeVisible();
  expect(
    within(day()).getByText("650 kcal of it still to be sent."),
  ).toBeVisible();

  const [entry] = await listQueue();
  server.online = true;
  globalThis.fetch = (async (input: Request) =>
    input.url.includes("/sync")
      ? Response.json({ results: [{ status: "refused", detail: "no" }] })
      : Promise.reject(new TypeError("Failed to fetch"))) as typeof fetch;
  await act(sendQueue);
  await act(() => page.invalidateQueries());
  expect((await listQueue())[0].id).toBe(entry.id);
  expect(await within(day()).findByText("Not saved")).toBeVisible();
  expect(within(day()).getByText("800 kcal", { selector: "p" })).toBeVisible();
  expect(screen.queryByText(/still to be sent/)).toBeNull();
  expect(screen.getByRole("button", { name: "Today800 kcal" })).toBeVisible();
  cleanup();
  await waitingMeal({ kcal: 300 });
  show(<Tile summary={summary(SUNDAY, 800)} />);
  expect(
    await screen.findByText("+300 kcal waiting on this phone"),
  ).toBeVisible();
});

it("asks before deleting, and then puts the focus on the heading above", async () => {
  onServer(meal());
  favourite("Ramen", 650);
  await showPage();
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  for (const [section, name] of [
    ["Day", "Curry"],
    ["Favourites", "Ramen"],
  ]) {
    const region = within(screen.getByRole("region", { name: section }));
    fireEvent.click(region.getByRole("button", { name: new RegExp(name) }));
    confirm.mockReturnValue(false);
    click("Delete");
    expect(confirm).toHaveBeenLastCalledWith(`Delete "${name}"?`);
    expect(server.puts.filter((p) => p.body.name === name)).toEqual([]);
    confirm.mockReturnValue(true);
    click("Delete");
    await waitFor(() => expect(region.getByRole("heading")).toHaveFocus());
    expect(region.queryByRole("listitem")).toBeNull();
  }
});

it("a meal moved to another day leaves the focus on the heading", async () => {
  onServer(meal());
  await showPage();
  fireEvent.click(within(day()).getByRole("button", { name: /Curry/ }));
  type("Day", "2026-12-19");
  saveRow();
  await waitFor(() => expect(within(day()).getByRole("heading")).toHaveFocus());
  expect(within(day()).queryByRole("listitem")).toBeNull();
});

it("after the first setup the focus is on the day", async () => {
  await showPage();
  type(GOAL, "2000");
  click("Save");
  await screen.findByRole("region", { name: "Settings" });
  expect(within(day()).getByRole("heading")).toHaveFocus();
});

it("the button keeps the focus while its save runs", async () => {
  server.settings = settings();
  onServer(meal());
  await showPage();
  fireEvent.click(within(day()).getByRole("button", { name: /Curry/ }));
  type("kcal", "900");
  type(GOAL, "2000");
  const release = hold("PUT");
  for (const section of [day(), settingsForm()]) {
    const button = within(section).getByRole("button", { name: "Save" });
    button.focus();
    fireEvent.click(button);
    await waitFor(() =>
      expect(button).toHaveAttribute("aria-disabled", "true"),
    );
    expect(button).toBeEnabled();
    expect(button).toHaveFocus();
  }
  await release();
  await waitFor(() => expect(server.puts).toHaveLength(2));
});
