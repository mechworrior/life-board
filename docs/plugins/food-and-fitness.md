# Food and Fitness: design notes

Both are built: `api/lifeboard/plugins/food/` and `web/plugins/food/`, and the same folders named `fitness`. Follow [the authoring guide](authoring.md); this page says what is special about these two. Facts about the code were checked on 20 Dec 2026.

**In short:** every entry stores its own calendar day, set on the device. A new goal never changes the past. Settings live in each plugin's own tables. No contract change, ADR, background job or MCP tool is needed.

## 1. Rules for both

### Which day an entry belongs to
- Each row has a `day` (a date, no time). The form fills it in from the device's clock, shows it, and lets the user change it. The server never works it out again, so an entry sent two days late keeps its day.
- A day runs from 04:00 to 04:00: at 00:30 the form offers yesterday's date. "Today" follows the same rule everywhere: the date of (local time minus 4 hours).
- The shared code for this: `api/lifeboard/core/days.py` on the server, `web/api-client/src/days.ts` on the device. Days before 2000 and after 2099 are refused.
- Travelling: the device's clock decides, and old entries never move. A flight can make one day longer or shorter. A goal saved after flying west past midnight can end a day later, when the goal saved before it starts; saving it again fixes that. We accept both.

### "Today" on the server
`summary()` gets UTC times and nothing about the device (`DateRange` in `api/lifeboard/core/plugin.py`).

- **The tile needs no time zone.** The summary returns several days (or weeks), including the next one. The tile shows the one its own clock says, or "no data" if it is not there. So an old summary, shown offline, never passes yesterday off as today.
- **Reminders use a stored UTC offset**, `utc_offset_minutes`. When the device differs, the page says "Reminders use UTC+9, this device is on UTC+1", with a button "Use this device's time". It never switches by itself: a phone abroad and a PC at home would keep changing it back.
- An offset is enough in Japan, which has no summer time. Elsewhere reminders are an hour off after a clock change until the button is pressed. A zone name would fix that, but `ZoneInfo("Asia/Tokyo")` fails with the project's Python on Windows without the `tzdata` package, a new dependency (decision 5).

### Settings: own table or contract addition?
- **Own table in each plugin:** one small table and one form per plugin. `summary()` can read it through `ctx.session`. Weak point: the offset is stored twice, so a trip takes two taps.
- **Contract addition:** a settings model on `ServerPlugin`, a core table and route, a form built by the shell, and an ADR.

**Recommendation: own table.** It works today with less code. If a third plugin needs the offset, move only the offset to the core.

### Goals that change
A goal is a row with `from_day` and a value. The goal for a day is the row with the latest `from_day` up to that day; if two have the same one, the newest `updated_at` wins. Saving a goal adds a row from today. An empty value means "no goal from here on". Earlier days keep theirs.

### Writing, correcting and deleting offline
The rules of [ADR 0017](../adr/0017-offline-queue-and-sync-contract.md), as in `web/plugins/library/src/api.ts` and `items.ts`:

| Entry | Offline |
|---|---|
| New | Queued with `sendOrQueue`. The form says "Saved on this device". |
| Still waiting | Can be corrected or deleted with `editRow`. A delete is sent too, with `deleted_at`: the server may already have the first version. |
| Already on the server | Read only; the form says a change needs a connection. A full copy from an old screen could undo a change from another device. |
| Goals and settings | Need a connection. |

- The form makes one UUID when it opens, so a double tap saves one entry.
- Set `worksOffline` on the quick action, and `offlineWrites: true` as Library does. Without it the page says "Changes here need a connection", although logging works (`web/shell/src/screens/apps.tsx`).
- **Offline copy:** one route, `GET /log`, returns all that the page and the form need. `pullOffline` stores the answer as one row with `updateCopy` and replaces it each time, so no change feed is needed. A save that reached the server pulls it again (`refreshCopy`), so what was saved online is there offline too. The page puts waiting rows on top, by id.

### How an attention item behaves
- The contract has no "dismiss". Each summary works the items out again, and one goes away when its condition is false.
- **The phone home screen has no attention list and no badges** (`PhoneHome` in `web/shell/src/screens/home.tsx`). So the tile shows the reminder as a line of text, from `summary.attention`. The desktop shows the list and the badge, but no tiles.
- Nothing is pushed. Home reloads summaries when it opens, when the app becomes visible again and after a save, not on a timer. A reminder can appear late.
- An entry logged offline clears the desktop's item only after the phone has sent it.

### Shared code
Both plugins use, on the server (`api/lifeboard/core/`): `put_row` (the last-write-wins upsert) and `write_transaction` in `writes.py`, `goal_for` in `days.py`, and `entries_page` in `entries.py`. On the device (`web/api-client/src/`):

| File | What it does |
|---|---|
| `rows.ts` | New, edited and waiting rows, with one `RowKind` per kind of row |
| `answers.ts` | The server's answer, or else the offline copy |
| `offline.ts` | The queue and the copy; `refreshCopy` |
| `days.ts`, `goals.ts` | Days, and which goal counts for a day |
| `ui.tsx` | Classes and small parts |
| `row-form.tsx` | A row in a list that opens into a form. When the row leaves the list, the focus goes to the `h3` of its `<section>`, or to the button that opens the section. |
| `settings-form.tsx` | `GoalForm` (the goal and the settings) and `OffsetNotice` |

While a save runs, its button is `aria-disabled` and does nothing. A `disabled` one would lose the keyboard focus.

### A page that stays open
- At 04:00 (Fitness: Monday 04:00) the query for "now" becomes another one. Keep the page and its forms mounted over that change: show the previous answer until the new one is there (Food: `keepPreviousData`; Fitness's `useLog` also keeps it when the new one fails), but only for the days it covers.
- While a row is being edited the page stays on the day or week that was open, so that the row and its form are not taken away (`useHeldDay` and `OpenForms` in `row-form.tsx`). It moves on when the form closes.
- A day the user chose stays; one that was not chosen follows the clock.
- `GoalForm` forgets a typed value once it is saved and the page has the saved one. Otherwise the old value would go out again later, over another device's change. So the mutation puts the saved goal and settings into the query data in `onSuccess`. What was typed while the save ran stays, and becomes a goal of its own.

## 2. Food

**Use.** Phone home, "Log meal". Tap a favourite, or type the kcal; the name is optional. Meal type and day are already chosen. Save. The sheet also has "Save as favourite", a checkbox that saves the favourite along with the meal, and "No dinner today", shown while the chosen day is today.

- **Meal type** by the device's clock: breakfast from 04:00, lunch from 11:00, dinner from 16:00. Snack is chosen by hand.
- **Tile:** "1,450 of 2,000 kcal", the reminder, and "+650 kcal waiting on this phone" on its own line. Added to the total, a meal could count twice when only the server's answer was lost. The reminder is hidden while a dinner waits on this phone.
- **Page** (one layout for phone and desktop): one day with total, goal and meals; arrows to other days; the last 7 days; favourites; settings. It has its own "Log meal" form, because the desktop has no quick actions row. The first visit asks for the goal and the reminder time.

**Tables.** All but settings also have `id` (UUID), `created_at`, `updated_at` and `received_at`; meals and favourites also `deleted_at`. An edit never moves `created_at`.

| Table | Fields |
|---|---|
| `food_meals` | `day`, `slot` (breakfast, lunch, dinner, snack), `name` (optional), `kcal` (0 to 20,000) |
| `food_favourites` | `name`, `kcal` |
| `food_goals` | `from_day`, `kcal` (1 to 20,000, or empty) |
| `food_settings` (one row) | `dinner_from` (16:00 to 23:59, empty: no reminder), `utc_offset_minutes`, `updated_at` |

A meal copies a favourite's name and kcal, so changing the favourite never changes old meals.

**Routes** under `/api/food`; every write is last write wins on `updated_at`:
- `GET /log?start=<day>&end=<day>`: those days' meals, all favourites and goals, the settings. The offline copy holds the last 14 days and tomorrow.
- `GET` and `PUT` for `/meals/{id}` and `/favourites/{id}`. An edit reads the row first; deleted rows are returned too.
- `PUT /goals/{id}` and `PUT /settings`.

**Sync handlers:** `meals` and `favourites`, each calling its `PUT` route's function.

**Summary.** "Today" comes from `range.end` and the offset (UTC until there are settings). Metrics: `today`, and `days` from 6 days ago to tomorrow, each with `day`, `kcal`, `goal_kcal` and `meals` (a count).

**Attention, "Log dinner":**
- Shown from `dinner_from` (default 20:00) until 04:00, if settings exist and today has no dinner.
- Id `food-dinner-<day>`, `action="quick"`, `quick_action="log-meal"`.
- It goes away when a dinner is logged, at 04:00, or with "No dinner today", which saves a dinner of 0 kcal named "Skipped". Deleting that dinner the same evening brings it back.
- The shell opens the sheet without arguments, so the sheet cannot know about the reminder. The clock chooses dinner; that is why `dinner_from` starts at 16:00.

**Agent.** `get_summary` gives 7 days of totals, and older ones with an older `end`. `entries()` lists meals, with `day`, `slot` and `kcal` in `data`. Its time filter uses `created_at`: when a meal was logged, not its day.

**Left out:** food databases, barcodes, nutrients, portions, photos, weight, push messages.

**Done when**
- End-to-end: offline on the phone, log a dinner from a favourite and correct it; log a second meal and delete it. Back online, the desktop shows exactly one meal, on the phone's day.
- `summary()` tests with a fixed `range`: no item at 19:59, one at 20:00 and 03:59, none at 04:00 or after a dinner. (Not in the browser test: the server uses the real time.)
- A new goal leaves yesterday's goal as it was.

## 3. Fitness

**Use.** Phone home, "Log workout", Save. Kind (earlier ones are offered), minutes and note are optional. Each entry counts as one workout, also two on one day.

- **Tile:** "2 of 3 workouts this week", the reminder, and a waiting line as in Food.
- **Page** (one layout): this week against the goal, the last 4 weeks, settings. A past week opens to show its workouts; "Show earlier weeks" adds 4 more, so any workout can be corrected. A week kept past Monday 04:00 by an edit (section 1) gets the title "An earlier week".
- The reminder is hidden on the phone when the workouts waiting there reach the goal.

**Week.** Monday 04:00 to Monday 04:00, by the `day` of each workout. The first day is a constant, not a setting: changing it would regroup old weeks and could turn a met goal into a missed one.

**Tables**, with the same extra columns as in Food:

| Table | Fields |
|---|---|
| `fitness_workouts` | `day`, `kind`, `minutes` (1 to 1,440), `note`; all but `day` optional |
| `fitness_goals` | `from_day`, `per_week` (1 to 14, or empty) |
| `fitness_settings` (one row) | `utc_offset_minutes`, `updated_at` |

A week uses the goal valid on its Sunday. A change on Wednesday counts for this week, and past weeks stay as they were. If a device with a clock ahead of this one gave a goal a later day in this week, the new goal takes that day, or it would not count.

**Routes** under `/api/fitness`: `GET /log` as in Food (the copy holds 5 weeks and the next one, for the Monday after it was made), `GET` and `PUT /workouts/{id}`, `PUT /goals/{id}`, `PUT /settings`. **Sync handler:** `workouts`.

**Summary.** Metrics: `today`, and `weeks` from 4 weeks ago to next week, each with `start`, `done` and `goal`.

**Attention, "1 workout left this week":**
- Shown from Saturday 04:00 to Monday 04:00, if settings and a goal exist and the goal is not reached. If more are missing, the title says how many; otherwise being further behind would show nothing.
- Id `fitness-week-<Monday's date>`, `action="quick"`, `quick_action="log-workout"`.
- It goes away when enough workouts are logged, when the goal is lowered or removed, or on Monday at 04:00. There is no "I am ill" button.

**Agent.** As in Food: `get_summary` for weeks, `entries()` for workouts.

**Left out:** watch imports, training plans, sets and weights, streaks, a timer.

**Done when**
- End-to-end: log a workout offline on the phone. Back online, the desktop's count goes up by exactly one.
- `summary()` tests, goal 3 with 2 done: no item on Saturday at 03:59, one at 04:00, none after the third workout or on Monday at 04:00.
- A goal changed on Wednesday counts for this week, not for last week.

## 4. Decisions

Tony agreed to all five on 21 Dec 2026.

1. **A day ends at 04:00**, not at midnight, so a snack at 00:30 counts for the evening before.
2. **"Log dinner" appears at 20:00.** The time can be changed in the app.
3. **Fitness reminds on Saturday and Sunday**, in a week that starts on Monday, also when more than one workout is missing.
4. **On the phone, a line in the tile is the reminder** for now. An attention list on the phone home would be a separate change to the shell.
5. **Reminders use a stored UTC offset.** A zone name would need the `tzdata` package; we add it only if Tony spends long periods in a country with summer time.
