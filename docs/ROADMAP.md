# Life-Board roadmap

This file is for the agent that coordinates Life-Board work across Claude Code sessions. It describes what the finished system should do, what each milestone delivers, how milestones depend on each other, and the rules every session follows.

This file mirrors Tony's plan doc as of 5 Nov 2026. Agents can't read the plan, so if something here looks wrong or incomplete, ask Tony; don't resolve it silently. The rules every session follows are in `AGENTS.md`.

## 1. The end state

Life-Board is one personal web app (a PWA on the phone, a browser tab on the desktop). It hosts small apps Tony builds for himself as plugins, and an AI agent can read the same data over MCP.

A normal day, once it's finished:

- **Phone, morning.** Home shows quick actions (Log meal, Log workout, Add item) and a short stack of tiles. Logging works with no signal; entries queue and sync later.
- **In a bookshop, no signal.** "Check owned" answers from the offline catalog copy: owned, different edition, lent, wishlist or not found.
- **Desktop.** Home shows a sidebar and an app launcher. Each app logo carries a notification badge, beside a "Needs your attention" list ("Review PR #14", "Log dinner"). Clicking an item opens that app's page.
- **Claude on the phone.** "What needs me today?" or "Do I already own vol. 25?" The agent calls the MCP tools and gets the same `summary()` data the dashboard shows.
- **Adding an app** takes about an evening: `make new-plugin` scaffolds both sides, then follow `docs/plugins/authoring.md`.

Not goals: a task manager, Notion as a backend, work email, multi-user.

## 2. Invariants (every session, every milestone)

**Stack**
- Backend: Python, FastAPI, uv, SQLite with SQLModel, Alembic, pytest.
- Frontend: TypeScript, Vite, React, TanStack Router and Query, Tailwind with shadcn/ui, lucide-react icons, Vitest, Biome, pnpm.
- TypeScript is pinned to 6.0.3 until openapi-typescript supports TS 7.

**API types**
- Pydantic is the source of truth.
- `web/api-client` is generated from the OpenAPI schema and never edited by hand.
- CI fails if the client is stale.

**Plugin contract**
- Plugin id = route prefix `/api/<id>` = table prefix `<id>_`.
- The server owns `name` and `description`, served at `/api/plugins`. The web side owns `icon`, `surface` and the UI.
- `summary()` returns structured data (`Summary.metrics` and `Summary.attention`), never HTML.
- Notifications come only from `Summary.attention`. The shell builds badges and the attention list from it, and the agent reads the same list.
- `QuickAction` = `{ id, label, icon, Sheet, worksOffline }`.
- Plugins never import each other. Shared code lives in `web/shell` and `api/lifeboard/core`.

**Sync and data**
- Every write is safe to send twice: device-generated UUIDs, upsert `PUT`, last write wins on `updated_at`.
- Deletes are soft (`deleted_at`).

**Agent**
- The agent reads the API, never the UI.
- Tools are read-only until write tools are explicitly approved. Write tools will need confirmation.
- The MCP token is separate from the browser login.
- Every agent call is logged.

**Portability**
- Config comes only from env vars (`.env.example`). No cloud SDKs in app code.
- Images are multi-arch (amd64 + arm64).
- Everything runs from `docker compose up`. AWS files arrive only in M8.

**Quality**
- Small, testable steps, tested against fake data. Tests never hit the network; use recorded fixtures.
- Check current library docs instead of relying on memory.

## 3. Milestones

Status as of 20 Dec 2026: M0, M1, M2 done (PR #1, PR #2 merged 5 Nov 2026); M3 Library done (PR #3), with ISBN barcode scanning (PR #4). M4 offline queue + sync done (PR #12). M5 agent access done (PR #11). M7 GitHub plugin done (PR #13). M6 backups done (PR #14).

The PR that completes a milestone updates its status line here.

Format: **Goal**, the scope that's **In**, what's **Out**, what it **Needs**, what can run in **Parallel**, and **Done when**.

### M0 — Skeleton ✅ (done 3 Nov 2026)
- **Delivered:** monorepo, FastAPI health route, Vite shell, Caddy HTTPS, Alembic, generated client, CI with multi-arch builds.
- **Deviations:** Biome instead of ESLint; TS 6.0.3; settings as a plain dataclass.

### M1 — Shell + plugin registry ✅ (done 5 Nov 2026, PR #1)
- **Delivered:** server and web plugin registries, `/api/plugins` and `/api/summaries` (one failing plugin can't break the others), a dummy plugin on both sides (since unregistered: its folders are now only the `make new-plugin` template), phone and desktop home screens.
- **Goal:** settle navigation and the plugin mechanics, with fake data.
- **In:**
  - Server registry: mount `/api/<id>`, enforce the table prefix, require unique ids, serve `/api/plugins`.
  - Summaries route, so one failing plugin can't break the others.
  - A dummy plugin on both sides, with one quick action.
  - Phone home: quick actions, tile stack, bottom tabs (Home / Apps / Sync / Settings).
  - Desktop home: sidebar, plus an app launcher with badges beside "Needs your attention".
- **Design baseline:** the Life-Board shell mock (Tony has the link).
- **Out:** auth, real plugins, offline.
- **Done when:** adding a folder plus one registry line makes a new app appear on both home screens.

### M2 — Auth ✅ (done 5 Nov 2026, PR #2)
- **Delivered:** passkey-only login with one-time setup tokens, signed sessions, default-deny `AuthMiddleware`, CSRF header, JSON body middleware, startup refusal without `SESSION_SECRET` and `MCP_TOKEN`, e2e tests with a virtual authenticator.
- **Goal:** only Tony gets in.
- **In:**
  - Passkey login, sessions, protected API routes.
  - The app refuses to start if `SESSION_SECRET` or `MCP_TOKEN` is unset.
- **Needs:** M1, for the login UI in the shell.
- **Parallel:** the backend half can overlap with M3's backend.
- **Done when:** unauthenticated requests are refused in API and E2E tests.

### M3 — Library plugin, books, online ✅
- **Goal:** the first real daily-use app.
- **In:**
  - Tables, including the FTS5 trigram search table.
  - NDL Search ISBN lookup and the daily retry for books still missing details. When NDL clearly does not have the book, the retries stop and the app says "Not found, fill in by hand" (Tony, 21 Dec 2026).
  - Text normalization; `check_owned` and `series_status`. A title without a volume is owned only when it is the exact title; similar titles, and a series of which some volumes are owned, are "maybe" (Tony, 21 Dec 2026).
  - Upsert `PUT`.
  - The desktop page (search, filters, table or cover grid) and the `MobilePage`.
  - Quick actions `add-item` and `check-owned`.
  - `summary()`.
- **Design:** the plan's "Library plugin design (M3)" section.
- **Needs:** M1 for registration and all web work. The backend slice doesn't need it and is in progress on `m3-library-api`.
- **Done when:** an item added on the phone shows up on the desktop, and search finds it.

### M4 — Offline queue + sync ✅ (done 20 Dec 2026, PR #12)
- **Delivered:** the queue, `POST /api/sync` and the Library copy (ADR 0017), and an installable app that opens offline (ADR 0018). New books are queued; changing a book the server has still needs a connection.
- **Goal:** logging works with no signal.
- **In:**
  - IndexedDB queue, `POST /api/sync`, pending badges, PWA install.
  - A full offline copy of the library catalog, so `check-owned` works offline.
- **Needs:** M2 (sync is a protected route) and M3 (the first user).
- **Done when:** the offline Playwright test passes with exactly one synced item.

### M5 — Agent access ✅ (done 20 Dec 2026, PR #11)
- **Delivered:** a read-only MCP server at `/mcp` on the official SDK (ADR 0015), the optional `entries()` contract (ADR 0016), and a log line per call. The "do I already own X?" test asks through a real MCP client (`api/tests/library/test_library_mcp.py`).
- **Goal:** Claude can answer from Life-Board data.
- **In:**
  - MCP server at `/mcp` with token auth and call logging.
  - Tools: `list_plugins`, `get_summary`, `get_entries`, and the plugin tools `library_check_owned` and `library_series_status`.
- **Needs:** M1 (registry) and M3 (library summary and tools).
- **Parallel:** can overlap with M4.
- **Done when:** an MCP client asks "do I already own X?" and gets the right answer.

### M6 — Backups ✅ (done 20 Dec 2026, PR #14)
- **Delivered:** an opt-in `backup` container that stores a checked snapshot every night, and a restore command that keeps the replaced database (ADR 0020, `docs/OPERATIONS.md`). CI's `backup` job does the round trip with the same image and commands while the app writes.
- **In:** a nightly SQLite snapshot to any S3-compatible bucket (MinIO locally), and a tested restore script.
- **Needs:** M0 only.
- **Parallel:** with anything. Good filler work.
- **Done when:** the backup and restore round-trip passes in CI.

### M7 — GitHub plugin ✅ (done 20 Dec 2026, PR #13)
- **Delivered:** Tony's open PRs with their CI state, review requests and assigned issues, refreshed every 10 minutes into the plugin's own tables. Review requests, failing CI on his own PRs and a token that GitHub refuses are attention items. The agent reads the same through `get_summary` and `get_entries`. Background jobs joined the plugin contract (ADR 0019), and Library's daily retry uses them too.
- **Scope (Tony's decision):** personal repos only, those of `mechworrior` and of the account the token belongs to. Read-only. Work repos never appear.
- **In:** open issues and PRs assigned to Tony, cached for the home screens. Review requests become attention items. Desktop-focused page.
- **Needs:** M1.
- **Parallel:** with M3 to M6.

### M8 — Launch on AWS
- **In:**
  - A new `aws` folder under `deploy/` with infrastructure as code: one t4g.micro in Tokyo, port 443 only, Session Manager instead of SSH, an IAM role for the backup bucket (leave the `BACKUP_S3_*` keys empty; a container reaches the role only if the instance metadata hop limit is 2).
  - A budget alert and CloudWatch alarms.
- **Needs:** M2 and M6 at minimum; ideally M0 to M7.
- **Done when:** it's live over HTTPS and added as a custom connector in mobile Claude.

### After M8, each about an evening, with `make new-plugin` and the Library plugin as the example
- **Food** (built): meal log, kcal against a goal, "log dinner" attention item, offline writes. Design: [notes](plugins/food-and-fitness.md).
- **Fitness** (built): workouts against a weekly goal, "one workout left" attention item, offline writes. Design: [notes](plugins/food-and-fitness.md).
- **Ani Colle** (designed): the Library grows to figures and goods, with preorders and JAN barcodes. Design: [notes](plugins/ani-colle.md).
- **Collection split** (designed, waiting for Tony): figures and goods move to their own Collection app; Library goes back to books; the two are joined by franchise. Design: [notes](plugins/collection-split.md).
- **Finance** (designed, waiting for Tony): card spending from issuers' CSV statements, categories and budgets, linked to Library and Collection purchases. Design: [notes](plugins/finance.md).
- **Email:** one inbox across personal accounts only (no work email), unread and needs-reply counts, `summary()` for "what needs a reply today?". Read-only first.

### Known limits
- Only JSON (or untyped) request bodies under `/api` are capped, at 1 MiB, when signed in (`JsonBodyMiddleware`); other signed-in bodies are not capped by the app. Any body without a valid session is capped at 16 KiB (`ANON_MAX_BODY`).

## 4. Dependency graph

```mermaid
graph LR
  M0 --> M1
  M0 --> M6
  M1 --> M2
  M1 --> M3
  M1 --> M7
  M3 --> M4
  M2 --> M4
  M3 --> M5
  M2 --> M8
  M6 --> M8
  M8 --> Food & Fitness & Email
  M0 -. backend slice .-> M3b[M3 backend]
  M3b --> M3
```

Safe to run in parallel:
- M1 with M3's backend (now)
- M6 with anything
- M7 with M3 to M6
- M4 with M5

## 5. Coordination rules

**Branches**
- One branch per milestone or slice: `m<N>-<slug>`.
- A slice touches only its own folders. Shared code (`api/lifeboard/core`, `web/shell`, the registries) belongs to whichever branch owns that milestone. Others treat it as read-only.

**Merge order**
- Merge in dependency order. The later branch rebases.

**After a rebase**
- **Alembic:** never leave two heads on `main`. AGENTS.md (Safety) says when to run `alembic merge` and when to re-point the migration.
- **API client:** regenerate it (`make api-client`). Never hand-merge it.

**Contract changes**
- Any change to `WebPlugin`, `QuickAction`, `ServerPlugin`, `McpTool`, `Summary` or `AttentionItem` needs Tony's approval and a plan update first.
- Contract changes happen only on the branch that owns `core` at the time.

**Dependencies**
- Ask Tony before adding anything beyond the stack.

**Every session ends with a report covering:**
- status against the done-when;
- deviations and decisions made;
- extra dependencies added;
- open questions;
- what the next milestone needs.

The coordinating agent turns that report into plan updates for Tony to approve.

**Escalate to Tony** for:
- contract changes;
- new dependencies;
- anything touching secrets, auth or hosting;
- scope that isn't in this file;
- anything in this file that looks wrong or stale (the plan is Tony's; agents can't read it).

## 6. Open questions (from the plan)
- Is there an existing AWS account? Having one rules out the new-customer credits.
- A custom domain now, or the EC2 public address until launch?
- Should the agent get write tools after M5, and with what confirmation step?
- Email: which personal accounts and providers? Read-only, or archive and send too?
