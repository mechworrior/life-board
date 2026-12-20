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
  type FoodMealOut,
  type FoodSettingsOut,
  isDay,
  isNewer,
  listQueue,
  type Summary,
  sendQueue,
} from "@lifeboard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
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
      if (kind === "settings") server.settings = body;
      else put(kind, id, body);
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

const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const day = () => screen.getByRole("region", { name: "Day" });

async function showPage() {
  show(<Page />);
  await screen.findByRole("region", { name: "Day" });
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
