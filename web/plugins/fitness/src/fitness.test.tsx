// Fitness's sheet, page and tile against a small stand-in for the server, online and offline.
import "fake-indexeddb/auto";
import {
  addDays,
  clearOfflineData,
  deviceOffset,
  enqueue,
  type FitnessGoalOut,
  type FitnessLog,
  type FitnessSettingsOut,
  type FitnessWorkoutOut,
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
import LogWorkoutSheet from "./LogWorkoutSheet";
import {
  parseMinutes,
  parsePerWeek,
  recentKinds,
  weekGoal,
  weekOf,
  weekText,
} from "./lib";
import Page from "./Page";
import { Tile } from "./Tile";

// Wednesday evening by this device's clock, whatever its time zone. The week: 14 to 20 December.
const EVENING = new Date(2026, 11, 16, 20, 30);
const WEDNESDAY = "2026-12-16";
const MONDAY = "2026-12-14";
const T0 = "2026-01-01T00:00:00.000Z";

const at = (...time: [number, number, number, number, number]) =>
  vi.setSystemTime(new Date(...time));
// An open app notices the time when it becomes visible again.
const look = () =>
  act(() => void document.dispatchEvent(new Event("visibilitychange")));

// ---- the stand-in server ----

type Row = { updated_at: string };

function fakeServer() {
  const server = {
    online: true,
    loseAnswers: false, // takes a write, but the device never hears of it
    holds: "", // a method whose answers wait for `held`
    held: Promise.resolve(),
    beforePut: undefined as (() => void) | undefined, // another device is just ahead
    workouts: new Map<string, FitnessWorkoutOut>(),
    goals: new Map<string, FitnessGoalOut>(),
    settings: null as FitnessSettingsOut | null,
    puts: [] as { path: string; body: Record<string, unknown> }[],
  };
  const tables = { workouts: server.workouts, goals: server.goals } as Record<
    string,
    Map<string, Row>
  >;
  const put = (kind: string, id: string, body: Row) => {
    const old = tables[kind].get(id);
    if (old && !isNewer(body.updated_at, old.updated_at))
      return old.updated_at === body.updated_at;
    tables[kind].set(id, { deleted_at: null, ...body, id } as Row);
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
        workouts: [...server.workouts.values()].filter(
          (w) => !w.deleted_at && w.day >= start && w.day <= end,
        ),
        goals: [...server.goals.values()],
        settings: server.settings,
      });
    }
    if (url.pathname === "/api/sync") {
      const { operations } = await request.json();
      return Response.json({
        results: operations.map(
          (o: { kind: string; id: string; body: Row }) => ({
            status: put(o.kind, o.id, o.body) ? "applied" : "kept",
          }),
        ),
      });
    }
    if (request.method === "PUT") {
      const body = await request.json();
      server.puts.push({ path: url.pathname, body });
      server.beforePut?.();
      if (kind !== "settings") put(kind, id, body);
      else if (
        !server.settings ||
        isNewer(body.updated_at, server.settings.updated_at)
      )
        server.settings = body;
      if (server.loseAnswers) throw new TypeError("Failed to fetch");
      return Response.json(
        kind === "settings" ? server.settings : tables[kind].get(id),
      );
    }
    const row = tables[kind]?.get(id);
    return Response.json(row ?? {}, { status: row ? 200 : 404 });
  }) as unknown as typeof fetch;
  return server;
}

let server: ReturnType<typeof fakeServer>;

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: EVENING });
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

const workout = (over: Partial<FitnessWorkoutOut> = {}): FitnessWorkoutOut => ({
  id: crypto.randomUUID(),
  day: WEDNESDAY,
  kind: "Run",
  minutes: 30,
  note: null,
  created_at: T0,
  updated_at: T0,
  deleted_at: null,
  ...over,
});
function onServer(...workouts: FitnessWorkoutOut[]) {
  for (const w of workouts) server.workouts.set(w.id, w);
}
const goal = (from_day: string, per_week: number | null, updated_at = T0) => ({
  id: crypto.randomUUID(),
  from_day,
  per_week,
  updated_at,
});
function setUp(...goals: FitnessGoalOut[]) {
  server.settings = { utc_offset_minutes: deviceOffset(), updated_at: T0 };
  for (const g of goals) server.goals.set(g.id, g);
}

/** Holds back the answers to one method until the returned function is called. */
function hold(method: "PUT" | "GET") {
  let release = () => {};
  server.held = new Promise((resolve) => {
    release = resolve;
  });
  server.holds = method;
  return () => act(async () => release());
}
const pause = () => act(() => new Promise((go) => setTimeout(go, 20)));

const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const click = (name: string | RegExp) =>
  fireEvent.click(screen.getByRole("button", { name }));
const region = (name: string) => screen.getByRole("region", { name });
const thisWeek = () => region("This week");
const row = (name: string | RegExp) =>
  within(thisWeek()).findByRole("button", { name });

async function showPage() {
  const client = show(<Page />);
  await screen.findByRole("region", { name: "This week" });
  return client;
}

/** How many PUTs have gone out, answered or not. */
const sent = () =>
  vi
    .mocked(globalThis.fetch)
    .mock.calls.filter(([request]) => (request as Request).method === "PUT")
    .length;

// The settings form on the page has a Save too.
const saveRow = () =>
  fireEvent.click(within(thisWeek()).getByRole("button", { name: "Save" }));

// ---- lib ----

it.each([
  ["2026-12-14", MONDAY],
  ["2026-12-20", MONDAY],
  ["2026-12-21", "2026-12-21"],
  ["2026-12-31", "2026-12-28"],
  ["2027-01-03", "2026-12-28"],
  ["2027-01-04", "2027-01-04"],
  ["2024-03-03", "2024-02-26"],
])("%s is in the week of Monday %s", (day, monday) => {
  expect(weekOf(day)).toBe(monday);
});

it("names a week over New Year", () => {
  expect(weekText("2026-12-28")).toBe("28 Dec to 3 Jan");
});

it("a goal changed on Wednesday counts for this week, not for last week", () => {
  const old = goal("2026-12-01", 3);
  const goals = (per_week: number | null) => [
    old,
    goal(WEDNESDAY, per_week, "2026-12-16T01:00:00Z"),
  ];
  for (const changed of [4, 1, null]) {
    expect(weekGoal(goals(changed), "2026-12-07")).toBe(3);
    expect(weekGoal(goals(changed), MONDAY)).toBe(changed);
    expect(weekGoal(goals(changed), "2026-12-21")).toBe(changed);
  }
  expect(weekGoal([goal("2026-12-21", 5)], MONDAY)).toBeNull();
});

it("reads numbers as people type them, and refuses the rest", () => {
  expect(["", "  ", "45", " 45 ", "４５", "1440"].map(parseMinutes)).toEqual([
    null,
    null,
    45,
    45,
    45,
    1440,
  ]);
  for (const bad of ["0", "-5", "1441", "1.5", "1e2", "abc", "9".repeat(400)])
    expect(parseMinutes(bad)).toBeUndefined();
  expect(["1", "14", ""].map(parsePerWeek)).toEqual([1, 14, null]);
  expect(["0", "15"].map(parsePerWeek)).toEqual([undefined, undefined]);
});

it("offers each kind once, the last one used first", () => {
  const used = (kind: string | null, hour: number) => ({
    kind,
    created_at: `2026-12-16T0${hour}:00:00Z`,
  });
  expect(
    recentKinds([
      used("run", 1),
      used("Swim", 3),
      used("Run", 4),
      used(null, 5),
    ]),
  ).toEqual(["Run", "Swim"]);
  const many = [1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => used(`K${n}`, n));
  expect(recentKinds(many)).toHaveLength(8);
});

// ---- the sheet ----

it("saves a workout with nothing typed, on the day of the clock", async () => {
  show(<LogWorkoutSheet />);
  expect(screen.getByLabelText("Day")).toHaveValue(WEDNESDAY);
  click("Save");
  const done = await screen.findByRole("status");
  expect(done).toHaveTextContent("Saved: Workout, Wednesday 16 December");
  expect(done).toHaveFocus();
  expect([...server.workouts.values()]).toMatchObject([
    { day: WEDNESDAY, kind: null, minutes: null, note: null },
  ]);
  expect(await listQueue()).toEqual([]);
});

it("offers the kinds used before, and saves everything typed", async () => {
  onServer(workout({ kind: "Swim", day: "2026-11-20" }));
  show(<LogWorkoutSheet />);
  fireEvent.click(await screen.findByRole("button", { name: "Swim" }));
  expect(screen.getByLabelText(/Kind/)).toHaveValue("Swim");
  expect(screen.getByRole("button", { name: "Swim" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  click("Swim"); // a second tap takes it back
  expect(screen.getByLabelText(/Kind/)).toHaveValue("");
  click("Swim");
  type(/Minutes/, "４５");
  type(/Note/, " 20 lanes\nfast ");
  type("Day", "2026-12-15");
  click("Save");
  await screen.findByText("Saved: Swim, 45 min, Tuesday 15 December");
  expect(server.puts[0].body).toMatchObject({
    day: "2026-12-15",
    kind: "Swim",
    minutes: 45,
    note: "20 lanes\nfast",
  });
});

it("on Monday at 00:30 it still offers Sunday, at 04:00 Monday", () => {
  at(2026, 11, 21, 0, 30);
  show(<LogWorkoutSheet />);
  expect(screen.getByLabelText("Day")).toHaveValue("2026-12-20");
  at(2026, 11, 21, 4, 0);
  look(); // a form left open follows the clock
  expect(screen.getByLabelText("Day")).toHaveValue("2026-12-21");
});

it("a form left open keeps the day that was chosen", () => {
  show(<LogWorkoutSheet />);
  type("Day", "2026-12-15");
  at(2026, 11, 17, 9, 0);
  look();
  expect(screen.getByLabelText("Day")).toHaveValue("2026-12-15");
});

it.each([true, false])(
  "a double tap saves one workout (online: %s)",
  async (online) => {
    server.online = online;
    show(<LogWorkoutSheet />);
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

it("a retry after a failed save is the same workout; the next one is another", async () => {
  show(<LogWorkoutSheet />);
  const real = globalThis.fetch;
  // The server takes the workout, but the answer is an error.
  globalThis.fetch = (async (input: Request) => {
    const answer = await real(input);
    return input.method === "PUT" ? Response.json({}, { status: 500 }) : answer;
  }) as typeof fetch;
  click("Save");
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not save.");
  expect(await listQueue()).toEqual([]);
  globalThis.fetch = real;
  click("Save");
  await screen.findByText(/^Saved:/);
  expect(server.workouts.size).toBe(1);
  click("Log another");
  expect(screen.getByRole("form", { name: "Log workout" })).toHaveFocus();
  click("Save");
  await screen.findByText(/^Saved:/);
  expect(server.workouts.size).toBe(2);
});

it("refuses what is not a workout, before anything is sent", () => {
  show(<LogWorkoutSheet />);
  type(/Minutes/, "0");
  click("Save");
  expect(screen.getByRole("alert")).toHaveTextContent("from 1 to 1440");
  type(/Minutes/, "");
  for (const bad of ["2026-12-18", ""]) {
    type("Day", bad);
    click("Save");
    expect(screen.getByRole("alert")).toHaveTextContent("up to tomorrow");
  }
  expect(server.puts).toEqual([]);
});

// ---- the page ----

it("shows this week against its goal, and the last 4 weeks against theirs", async () => {
  setUp(
    goal("2026-11-23", 2),
    goal("2026-12-07", 3),
    goal(WEDNESDAY, 4, "2026-12-16T01:00:00Z"),
  );
  onServer(
    workout({ kind: "Swim", note: "20 lanes" }),
    workout({ day: MONDAY }),
    workout({ day: "2026-12-13", kind: "Yoga", minutes: null }),
    workout({ day: "2026-12-06", deleted_at: T0 }),
    workout({ day: "2026-11-15", kind: "Too old" }),
  );
  await showPage();
  const week = within(thisWeek());
  expect(await week.findByText("2 of 4 workouts")).toBeVisible();
  expect(week.getByText("14 Dec to 20 Dec")).toBeVisible();
  expect(week.getAllByRole("listitem").map((r) => r.textContent)).toEqual([
    "Mon 14 DecRun30 min",
    "Wed 16 DecSwim20 lanes30 min",
  ]);
  const past = within(region("Last 4 weeks"));
  expect(past.getAllByRole("listitem").map((r) => r.textContent)).toEqual([
    "7 Dec to 13 Dec1 of 3 workouts",
    "30 Nov to 6 Dec0 of 2 workouts",
    "23 Nov to 29 Nov0 of 2 workouts",
    "16 Nov to 22 Nov0 workouts",
  ]);
  expect(screen.queryByRole("region", { name: "Next week" })).toBeNull();
});

it("an earlier week opens, so its workouts can be corrected", async () => {
  setUp(goal("2026-11-01", 3));
  const yoga = workout({ day: "2026-12-13", kind: "Yoga" });
  onServer(yoga, workout({ day: "2025-12-16", kind: "Wrong year" }));
  await showPage();
  const line = await screen.findByRole("button", { name: /^7 Dec to 13 Dec/ });
  expect(line).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(line);
  expect(line).toHaveAttribute("aria-expanded", "true");
  click(/Yoga/);
  type("Day", MONDAY);
  fireEvent.click(
    within(region("Last 4 weeks")).getByRole("button", { name: "Save" }),
  );
  expect(await row(/Yoga/)).toBeVisible();
  expect(server.workouts.get(yoga.id)?.day).toBe(MONDAY);

  for (let weeks = 4; weeks < 52; weeks += 4) {
    click("Show earlier weeks");
    await screen.findByRole("region", { name: `Last ${weeks + 4} weeks` });
  }
  // The page stayed while it asked for more.
  const old = await screen.findByRole("button", {
    name: /^15 Dec to 21 Dec1 workout$/,
  });
  fireEvent.click(old);
  expect(screen.getByText("Wrong year")).toBeVisible();
});

it("on a Sunday, a workout with tomorrow's date shows as next week's", async () => {
  at(2026, 11, 20, 12, 0);
  setUp(goal("2026-12-01", 3));
  onServer(workout({ day: "2026-12-21", kind: "Far away" }));
  await showPage();
  expect(
    await within(region("Next week")).findByText("Far away"),
  ).toBeVisible();
  expect(within(thisWeek()).getByText("0 of 3 workouts")).toBeVisible();
});

it("an open page moves on to the next week on Monday at 04:00", async () => {
  at(2026, 11, 21, 3, 59);
  setUp(goal("2026-12-01", 3));
  onServer(workout());
  await showPage();
  expect(await within(thisWeek()).findByText("1 of 3 workouts")).toBeVisible();
  at(2026, 11, 21, 4, 0);
  look();
  expect(await within(thisWeek()).findByText("0 of 3 workouts")).toBeVisible();
  expect(
    screen.getByRole("button", { name: "14 Dec to 20 Dec1 of 3 workouts" }),
  ).toBeVisible();
});

it("the first visit asks for a goal and keeps this device's time", async () => {
  await showPage();
  await screen.findByRole("region", { name: "Set up" });
  type("Workouts per week", "15");
  click("Save");
  expect(screen.getByRole("alert")).toHaveTextContent("from 1 to 14");
  type("Workouts per week", "3");
  click("Save");
  await screen.findByRole("region", { name: "Settings" });
  expect(screen.queryByRole("region", { name: "Set up" })).toBeNull();
  expect(server.settings?.utc_offset_minutes).toBe(deviceOffset());
  expect([...server.goals.values()]).toMatchObject([
    { from_day: WEDNESDAY, per_week: 3 },
  ]);
  expect(screen.getByText("0 of 3 workouts")).toBeVisible();
});

it("after the first visit's form the focus goes to this week", async () => {
  await showPage();
  await screen.findByRole("region", { name: "Set up" });
  const save = screen.getByRole("button", { name: "Save" });
  save.focus();
  fireEvent.click(save);
  await screen.findByRole("region", { name: "Settings" });
  expect(screen.getByRole("heading", { name: "This week" })).toHaveFocus();
});

it("a saved goal is not sent again over another device's newer one", async () => {
  setUp(goal("2026-12-01", 3));
  await showPage();
  await screen.findByRole("region", { name: "Settings" });
  type("Workouts per week", "5");
  click("Save");
  await within(thisWeek()).findByText("0 of 5 workouts");
  // Another device sets 2; this page hears of it only when it looks again.
  const other = goal(WEDNESDAY, 2, "2026-12-16T23:00:00.000Z");
  server.goals.set(other.id, other);
  click("Save");
  await waitFor(() =>
    expect(screen.getByLabelText("Workouts per week")).toHaveValue("2"),
  );
  expect(server.puts).toHaveLength(1);
});

it("a saved goal shows at once, not the old one until the next answer", async () => {
  setUp(goal("2026-12-01", 3));
  onServer(workout({ day: "2026-12-08" }));
  await showPage();
  await screen.findByRole("region", { name: "Settings" });
  type("Workouts per week", "5");
  const release = hold("PUT");
  click("Save");
  await waitFor(() => expect(sent()).toBe(1));
  const input = screen.getByLabelText("Workouts per week");
  const shown: (string | null)[] = [];
  new MutationObserver(() => shown.push(input.getAttribute("value"))).observe(
    input,
    { attributeFilter: ["value"] },
  );
  await release();
  const answer = hold("GET");
  expect(await within(region("Settings")).findByText("Saved")).toBeVisible();
  expect(screen.getByLabelText("Workouts per week")).toHaveValue("5");
  expect(within(thisWeek()).getByText("0 of 5 workouts")).toBeVisible();
  expect(
    screen.getByRole("button", { name: "7 Dec to 13 Dec1 of 3 workouts" }),
  ).toBeVisible();
  await answer();
  expect(shown).not.toContain("3"); // not for a moment either
});

it("a goal typed while a save runs is kept, and becomes a goal of its own", async () => {
  setUp(goal("2026-12-01", 3));
  await showPage();
  await screen.findByRole("region", { name: "Settings" });
  type("Workouts per week", "5");
  const release = hold("PUT");
  click("Save");
  await pause();
  type("Workouts per week", "6");
  click("Save"); // too early, so it does nothing
  await release();
  await within(thisWeek()).findByText("0 of 5 workouts");
  await pause();
  expect(screen.getByLabelText("Workouts per week")).toHaveValue("6");
  expect(screen.queryByText("Saved")).toBeNull();
  click("Save");
  await within(thisWeek()).findByText("0 of 6 workouts");
  expect([...server.goals.values()].map((g) => g.per_week)).toEqual([3, 5, 6]);
});

it("the button keeps the focus while its save runs, and a second press does nothing", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  setUp(goal("2026-12-01", 3));
  server.settings = {
    utc_offset_minutes: deviceOffset() === 540 ? 60 : 540,
    updated_at: T0,
  };
  onServer(workout());
  await showPage();
  fireEvent.click(await row(/Run/));
  type(/Minutes/, "50");
  type("Workouts per week", "5");
  click("Log workout");
  const form = (name: string) => within(screen.getByRole("form", { name }));
  const release = hold("PUT");
  const buttons = [
    form("Change Run").getByRole("button", { name: "Save" }),
    form("Log workout").getByRole("button", { name: "Save" }),
    within(region("Settings")).getByRole("button", { name: "Save" }),
    screen.getByRole("button", { name: "Use this device's time" }),
  ];
  for (const [n, button] of buttons.entries()) {
    button.focus();
    fireEvent.click(button);
    await waitFor(() =>
      expect(button).toHaveAttribute("aria-disabled", "true"),
    );
    expect(button).toBeEnabled();
    expect(button).toHaveFocus();
    await waitFor(() => expect(sent()).toBe(n + 1));
    fireEvent.click(button);
    await pause();
    expect(sent()).toBe(n + 1);
  }
  fireEvent.click(form("Change Run").getByRole("button", { name: "Delete" }));
  expect(confirm).not.toHaveBeenCalled();
  fireEvent.click(form("Change Run").getByRole("button", { name: "Back" }));
  expect(form("Change Run").getByLabelText(/Minutes/)).toHaveValue("50");
  await release();
  await waitFor(() => expect(server.puts).toHaveLength(4));
});

it("a device whose clock is slow still changes the goal and the reminder's clock", async () => {
  vi.spyOn(Date.prototype, "getTimezoneOffset").mockReturnValue(-540);
  const ahead = "2026-12-17T00:00:00.000Z";
  setUp(goal(WEDNESDAY, 3, ahead));
  server.settings = { utc_offset_minutes: 60, updated_at: ahead };
  await showPage();
  expect(
    await screen.findByText("Reminders use UTC+1, this device is on UTC+9."),
  ).toBeVisible();
  click("Use this device's time");
  await waitFor(() =>
    expect(screen.queryByText(/^Reminders use/)).not.toBeInTheDocument(),
  );
  expect(server.settings.utc_offset_minutes).toBe(540);
  type("Workouts per week", "4");
  click("Save");
  expect(await within(thisWeek()).findByText("0 of 4 workouts")).toBeVisible();
});

it.each([
  ["raised", "5", "1 of 5 workouts", 5],
  ["lowered", "1", "1 of 1 workout", 1],
  ["removed", "", "1 workout", null],
])(
  "a goal %s midweek changes this week only",
  async (_, typed, shown, per_week) => {
    setUp(goal("2026-12-01", 3));
    onServer(workout(), workout({ day: "2026-12-08" }));
    await showPage();
    await screen.findByRole("region", { name: "Settings" });
    type("Workouts per week", typed);
    click("Save");
    expect(await within(thisWeek()).findByText(shown)).toBeVisible();
    expect(
      screen.getByRole("button", { name: "7 Dec to 13 Dec1 of 3 workouts" }),
    ).toBeVisible();
    // The settings did not change, so they were not sent.
    expect(server.puts).toHaveLength(1);
    expect(server.puts[0].path).toMatch("/goals/");
    expect(server.puts[0].body).toMatchObject({
      from_day: WEDNESDAY,
      per_week,
    });
  },
);

it("a goal beats one that a device ahead of this one gave a later day", async () => {
  setUp(goal("2026-12-17", 5, "2026-12-16T23:00:00.000Z"));
  await showPage();
  await within(thisWeek()).findByText("0 of 5 workouts");
  type("Workouts per week", "2");
  click("Save");
  expect(await within(thisWeek()).findByText("0 of 2 workouts")).toBeVisible();
});

it("says when reminders go by another clock, and switches only when asked", async () => {
  const other = deviceOffset() === 540 ? 60 : 540;
  setUp(goal("2026-12-01", 3));
  server.settings = { utc_offset_minutes: other, updated_at: T0 };
  await showPage();
  expect(
    await screen.findByText(new RegExp(`^Reminders use UTC\\+${other / 60},`)),
  ).toBeVisible();
  expect(server.puts).toEqual([]);
  click("Use this device's time");
  await waitFor(() =>
    expect(screen.queryByText(/^Reminders use/)).not.toBeInTheDocument(),
  );
  expect(server.settings?.utc_offset_minutes).toBe(deviceOffset());
  expect(server.goals.size).toBe(1);
  expect(screen.getByRole("heading", { name: "This week" })).toHaveFocus();
});

it("corrects a saved workout and keeps what another device changed", async () => {
  setUp();
  const run = workout();
  onServer(run);
  await showPage();
  fireEvent.click(await row(/Run/));
  onServer({ ...run, note: "Hills", updated_at: EVENING.toISOString() });
  expect(screen.getByRole("form", { name: "Change Run" })).toHaveFocus();
  type(/Minutes/, "0");
  saveRow();
  expect(screen.getByRole("alert")).toHaveTextContent("from 1 to 1440");
  type(/Minutes/, "50");
  saveRow();
  const changed = await row(/RunHills50 min/);
  expect(changed).toHaveFocus();
  expect(server.workouts.get(run.id)).toMatchObject({
    note: "Hills",
    minutes: 50,
  });
});

it("says when another device changed the workout just before", async () => {
  setUp();
  const run = workout();
  onServer(run);
  await showPage();
  fireEvent.click(await row(/Run/));
  type(/Minutes/, "50");
  server.beforePut = () =>
    onServer({ ...run, minutes: 70, updated_at: "2999-01-01T00:00:00.000Z" });
  saveRow();
  expect(await within(thisWeek()).findByRole("alert")).toHaveTextContent(
    "Another device changed it just now.",
  );
  expect(server.workouts.get(run.id)?.minutes).toBe(70);
});

it("deletes only after a yes, and then the focus goes to the week", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  setUp();
  const run = workout();
  onServer(run, workout({ kind: "Swim" }));
  await showPage();
  fireEvent.click(await row(/Run/));
  click("Delete");
  expect(confirm).toHaveBeenCalledWith('Delete "Run"?');
  expect(server.puts).toEqual([]);
  confirm.mockReturnValue(true);
  click("Delete");
  await waitFor(() =>
    expect(screen.getByRole("heading", { name: "This week" })).toHaveFocus(),
  );
  expect(server.workouts.get(run.id)?.deleted_at).not.toBeNull();
  expect(within(thisWeek()).getAllByRole("listitem")).toHaveLength(1);
});

it("a workout moved to another week leaves the focus where it was listed", async () => {
  setUp();
  onServer(workout());
  await showPage();
  fireEvent.click(await row(/Run/));
  type("Day", "2026-12-13");
  saveRow();
  await waitFor(() =>
    expect(screen.getByRole("heading", { name: "This week" })).toHaveFocus(),
  );
  const last = screen.getByRole("button", { name: "7 Dec to 13 Dec1 workout" });
  fireEvent.click(last);
  click(/Run/);
  type("Day", WEDNESDAY);
  fireEvent.click(
    within(region("Last 4 weeks")).getByRole("button", { name: "Save" }),
  );
  await row(/Run/);
  expect(last).toHaveTextContent("0 workouts");
  expect(last).toHaveFocus();
});

it("when next week's only workout is deleted the focus goes to this week", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  at(2026, 11, 20, 12, 0);
  setUp();
  onServer(workout({ day: "2026-12-21" }));
  await showPage();
  fireEvent.click(await screen.findByRole("button", { name: /Run/ }));
  click("Delete");
  await waitFor(() =>
    expect(screen.queryByRole("region", { name: "Next week" })).toBeNull(),
  );
  expect(screen.getByRole("heading", { name: "This week" })).toHaveFocus();
});

it("next week's only workout, gone on another device, does not take the focus from a form", async () => {
  at(2026, 11, 20, 12, 0);
  setUp();
  const run = workout({ day: "2026-12-21" });
  onServer(run);
  const client = await showPage();
  await screen.findByRole("region", { name: "Next week" });
  click("Log workout");
  screen.getByLabelText(/Kind/).focus();
  server.workouts.delete(run.id);
  await act(() => client.invalidateQueries());
  await waitFor(() =>
    expect(screen.queryByRole("region", { name: "Next week" })).toBeNull(),
  );
  expect(screen.getByLabelText(/Kind/)).toHaveFocus();
});

it("on Monday at 04:00 the page does not jump to its heading when next week becomes this week", async () => {
  at(2026, 11, 21, 3, 59);
  setUp();
  onServer(workout({ day: "2026-12-21", kind: "Early" }));
  await showPage();
  await within(
    await screen.findByRole("region", { name: "Next week" }),
  ).findByText("Early");
  at(2026, 11, 21, 4, 0);
  look();
  expect(await within(thisWeek()).findByText("Early")).toBeVisible();
  expect(screen.queryByRole("region", { name: "Next week" })).toBeNull();
  await pause();
  expect(document.body).toHaveFocus();
});

it("while an edit holds the page on last week, the settings show this week's goal", async () => {
  at(2026, 11, 21, 3, 59);
  setUp(goal("2026-12-01", 3), goal("2026-12-21", 5));
  onServer(workout());
  await showPage();
  fireEvent.click(await row(/Run/));
  expect(screen.getByLabelText("Workouts per week")).toHaveValue("3");
  at(2026, 11, 21, 4, 0);
  look();
  expect(
    within(region("An earlier week")).getByText("1 of 3 workouts"),
  ).toBeVisible();
  expect(screen.getByLabelText("Workouts per week")).toHaveValue("5");
});

it("logs a workout for last week from the page, with that week open", async () => {
  setUp(goal("2026-12-01", 3));
  await showPage();
  const last = /^7 Dec to 13 Dec/;
  fireEvent.click(await screen.findByRole("button", { name: last }));
  click("Log workout");
  expect(screen.getByLabelText("Day")).toHaveValue(WEDNESDAY);
  type("Day", "2026-12-13");
  saveRow();
  await screen.findByText("Saved: Workout, Sunday 13 December");
  await waitFor(() =>
    expect(screen.getByRole("button", { name: last })).toHaveTextContent(
      "1 of 3 workouts",
    ),
  );
  expect(within(thisWeek()).getByText("0 of 3 workouts")).toBeVisible();
});

it.each(["This week", "Last 4 weeks"])(
  "Monday 04:00 closes no open form, and never calls last week this week (%s)",
  async (list) => {
    at(2026, 11, 21, 3, 59);
    setUp(goal("2026-12-01", 3));
    const day = list === "This week" ? WEDNESDAY : "2026-11-16";
    const run = workout({ day });
    onServer(run);
    await showPage();
    click("Log workout");
    type(/Kind/, "Half typed");
    if (list !== "This week")
      fireEvent.click(
        await screen.findByRole("button", { name: /^16 Nov to 22 Nov/ }),
      );
    fireEvent.click(await screen.findByRole("button", { name: /Run30 min/ }));
    const form = screen.getByRole("form", { name: "Change Run" });
    const minutes = within(form).getByLabelText(/Minutes/);
    fireEvent.change(minutes, { target: { value: "55" } });
    at(2026, 11, 21, 4, 0);
    look();
    expect(minutes).toBeVisible();
    expect(minutes).toHaveValue("55");
    expect(screen.queryByRole("region", { name: "This week" })).toBeNull();
    expect(screen.getByRole("region", { name: "An earlier week" }));
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await screen.findByRole("region", { name: "This week" });
    expect(server.workouts.get(run.id)?.minutes).toBe(55);
    expect(within(thisWeek()).getByText("0 of 3 workouts")).toBeVisible();
    expect(screen.getByDisplayValue("Half typed")).toBeVisible();
  },
);

it("a new week that can't be loaded keeps the page and a half typed form", async () => {
  at(2026, 11, 21, 3, 59);
  setUp(goal("2026-12-01", 3));
  onServer(workout());
  await showPage();
  click("Log workout");
  type(/Kind/, "Half typed");
  globalThis.fetch = (async () =>
    Response.json({}, { status: 500 })) as typeof fetch;
  at(2026, 11, 21, 4, 0);
  look();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Could not update this page",
  );
  expect(screen.getByDisplayValue("Half typed")).toBeVisible();
  expect(within(thisWeek()).getByText("0 of 3 workouts")).toBeVisible();
});

// ---- offline ----

it("what was saved, changed or set online is there when opened offline", async () => {
  setUp(goal("2026-12-01", 3));
  await pullLog();
  await showPage();
  // After each step: the next one refreshes the copy too, and would hide a step that does not.
  const copied = async () =>
    (await readCopy<FitnessLog>("fitness/log")).rows[0];
  click("Log workout");
  type(/Kind/, "Swim");
  saveRow();
  await screen.findByText(/^Saved: Swim/);
  await waitFor(async () =>
    expect((await copied()).workouts).toMatchObject([{ minutes: null }]),
  );
  click("Close");
  fireEvent.click(await row(/Swim/));
  type(/Minutes/, "45");
  saveRow();
  await row(/Swim45 min/);
  await waitFor(async () =>
    expect((await copied()).workouts).toMatchObject([{ minutes: 45 }]),
  );
  type("Workouts per week", "2");
  click("Save");
  await within(thisWeek()).findByText("1 of 2 workouts");
  await waitFor(async () => expect((await copied()).goals).toHaveLength(2));
  cleanup();
  server.online = false;
  await showPage();
  expect(await within(thisWeek()).findByText("1 of 2 workouts")).toBeVisible();
  expect(await row(/Swim45 min/)).toBeVisible();
});

it("a page opened offline asks the server again once there is a connection", async () => {
  setUp(goal("2026-12-01", 3));
  await pullLog();
  server.online = false;
  onlineManager.setOnline(false);
  await showPage();
  expect(await screen.findByText(/copy on this device/)).toBeVisible();
  onServer(workout({ kind: "From the desktop" }));
  server.online = true;
  act(() => onlineManager.setOnline(true));
  expect(await row(/From the desktop/)).toBeVisible();
  expect(screen.queryByText(/copy on this device/)).toBeNull();
});

it("a workout that is being sent is not called unsent", async () => {
  setUp(goal("2026-12-01", 3));
  await showPage();
  await within(thisWeek()).findByText("0 of 3 workouts");
  click("Log workout");
  const release = hold("PUT");
  saveRow();
  expect(await within(thisWeek()).findByText("1 of 3 workouts")).toBeVisible();
  expect(screen.queryByText(/to be sent/)).toBeNull();
  await release();
  await screen.findByText(/^Saved: /);
});

it("a workout the server refused is shown but does not count", async () => {
  setUp(goal("2026-12-01", 3));
  await logOffline("Run");
  server.online = true;
  const real = globalThis.fetch;
  globalThis.fetch = (async (input: Request) =>
    input.url.endsWith("/api/sync")
      ? Response.json({ results: [{ status: "refused", detail: "day: no" }] })
      : real(input)) as typeof fetch;
  await act(sendQueue);
  await showPage();
  expect(await row(/RunNot saved/)).toBeVisible();
  expect(within(thisWeek()).getByText("0 of 3 workouts")).toBeVisible();
  cleanup();
  await waiting();
  show(<Tile summary={summary(MONDAY, 0)} />);
  expect(
    await screen.findByText("+1 workout waiting on this phone"),
  ).toBeVisible();
});

async function logOffline(kind: string) {
  server.online = false;
  show(<LogWorkoutSheet />);
  type(/Kind/, kind);
  click("Save");
  await screen.findByText(/^Saved on this device/);
  cleanup();
}

it("a waiting workout can be corrected and is sent once, as corrected", async () => {
  await logOffline("Run");
  await showPage();
  fireEvent.click(await row(/Run/));
  type(/Minutes/, "25");
  type(/Kind/, "");
  saveRow();
  const waiting = await row(/WorkoutWaiting to send25 min/);
  expect(waiting).toBeVisible();
  expect((await listQueue()).map((e) => e.label)).toEqual(["Workout, 25 min"]);
  server.online = true;
  await act(sendQueue);
  expect([...server.workouts.values()]).toMatchObject([
    { kind: null, minutes: 25, day: WEDNESDAY },
  ]);
});

it("a waiting workout can be deleted, also when the server has had it", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(true);
  server.loseAnswers = true;
  show(<LogWorkoutSheet />);
  click("Save");
  await screen.findByText(/^Saved on this device/);
  cleanup();
  expect(server.workouts.size).toBe(1);
  server.online = false;
  await showPage();
  fireEvent.click(await row(/Workout.*Waiting/));
  click("Delete");
  await waitFor(() =>
    expect(within(thisWeek()).queryByRole("listitem")).toBeNull(),
  );
  server.online = true;
  await act(sendQueue);
  const [stored] = server.workouts.values();
  expect(stored.deleted_at).not.toBeNull();
});

it("offline, saved workouts and the goal are read only, and say why", async () => {
  setUp(goal("2026-12-01", 3));
  onServer(workout());
  await pullLog();
  await logOffline("Swim");
  await showPage();
  expect(await screen.findByText(/copy on this device/)).toBeVisible();
  expect(within(thisWeek()).getByText("2 of 3 workouts")).toBeVisible();
  expect(within(thisWeek()).getByText("1 still to be sent.")).toBeVisible();
  fireEvent.click(await row(/Run/));
  const form = within(screen.getByRole("form", { name: "Change Run" }));
  expect(form.getByLabelText(/Minutes/)).toBeDisabled();
  expect(form.getByText(/needs a connection/)).toBeVisible();
  expect(form.getAllByRole("button")).toHaveLength(1);
  expect(screen.getByLabelText("Workouts per week")).toBeDisabled();
});

it("an old copy never shows last week as this week, nor a week it lacks as empty", async () => {
  setUp(goal("2026-12-01", 3));
  onServer(workout(), workout({ day: "2026-11-16", kind: "Oldest" }));
  await pullLog();
  server.online = false;
  at(2026, 11, 21, 4, 0);
  await showPage();
  expect(await within(thisWeek()).findByText("0 of 3 workouts")).toBeVisible();
  expect(
    screen.getByRole("button", { name: "14 Dec to 20 Dec1 of 3 workouts" }),
  ).toBeVisible();
  cleanup();
  at(2026, 11, 28, 4, 0);
  await logOffline("Yoga");
  await showPage();
  expect(await within(thisWeek()).findByText(/not in the copy/)).toBeVisible();
  expect(within(thisWeek()).queryByText(/of 3 workouts/)).toBeNull();
  expect(within(thisWeek()).getByText("Yoga")).toBeVisible();
  click("Show earlier weeks");
  expect(
    await screen.findByRole("button", { name: /^16 Nov .*1 workout$/ }),
  ).toBeVisible();
  expect(
    screen.getByRole("button", { name: "9 Nov to 15 NovNo data" }),
  ).toBeVisible();
});

// ---- the tile ----

const summary = (monday: string, done: number, reminder = ""): Summary => ({
  metrics: {
    today: monday,
    weeks: [-1, 0, 1].map((n) => ({
      start: addDays(monday, 7 * n),
      done: n === 0 ? done : 0,
      goal: 3,
    })),
  },
  attention: reminder
    ? [
        {
          id: `fitness-week-${monday}`,
          title: reminder,
          action: "quick",
          quick_action: "log-workout",
        },
      ]
    : [],
});

const waiting = (over: Partial<FitnessWorkoutOut> = {}) => {
  const updated_at = EVENING.toISOString();
  const { id, ...body } = workout({ updated_at, ...over });
  const place = { plugin: "fitness", kind: "workouts", id };
  return enqueue({ ...place, body, label: "x" });
};

it("the tile shows this week, the reminder, and what waits on a line of its own", async () => {
  await waiting();
  await waiting({ day: "2026-12-13" }); // last week's
  await waiting({ deleted_at: T0 });
  show(<Tile summary={summary(MONDAY, 1, "2 workouts left this week")} />);
  expect(screen.getByText("1 of 3 workouts this week")).toBeVisible();
  expect(
    await screen.findByText("+1 workout waiting on this phone"),
  ).toBeVisible();
  expect(screen.getByText("2 workouts left this week")).toBeVisible();
});

it("waiting workouts that reach the goal take the reminder off this phone's tile", async () => {
  await waiting();
  await waiting();
  show(<Tile summary={summary(MONDAY, 1, "2 workouts left this week")} />);
  expect(
    await screen.findByText("+2 workouts waiting on this phone"),
  ).toBeVisible();
  expect(screen.queryByText("2 workouts left this week")).toBeNull();
});

it("an old summary never passes last week off as this week", () => {
  const old = (monday: string) => (
    <Tile summary={summary(monday, 2, "1 workout left this week")} />
  );
  show(old("2026-12-07"));
  expect(screen.getByText("0 of 3 workouts this week")).toBeVisible();
  expect(screen.queryByText(/left this week/)).toBeNull();
  cleanup();
  show(old("2026-11-30"));
  expect(screen.getByText("No data for this week.")).toBeVisible();
});

it("an open tile moves on to the next week on Monday at 04:00", () => {
  at(2026, 11, 21, 3, 59);
  show(<Tile summary={summary(MONDAY, 2, "1 workout left this week")} />);
  expect(screen.getByText("2 of 3 workouts this week")).toBeVisible();
  expect(screen.getByText("1 workout left this week")).toBeVisible();
  at(2026, 11, 21, 4, 0);
  look();
  expect(screen.getByText("0 of 3 workouts this week")).toBeVisible();
  expect(screen.queryByText("1 workout left this week")).toBeNull();
});

it("a tile without the expected metrics says so", () => {
  show(<Tile summary={{ metrics: { weeks: [null, "x"] }, attention: [] }} />);
  expect(screen.getByText("No data for this week.")).toBeVisible();
});
