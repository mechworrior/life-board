# Ani Colle: design notes

Tony's request (21 Dec 2026): grow the Library beyond manga into a figure and goods collection, taking hints from open-source collection managers. Working name **Ani Colle**; the name can change later. Facts about the code were checked on 21 Dec 2026 against `main` at `268971c`.

**In short:** Ani Colle is the Library with two more kinds of item, `figure` and `goods`. Manga and books keep working exactly as now. The plugin id stays `library`, so no table, route or offline copy is renamed; only the name shown on screen changes. One migration adds a few columns. No contract change and no new dependency. Money is in yen only.

## 1. What other collection managers do

Read on 21 Dec 2026, public pages only.

| Project | Licence, state | Idea worth taking | What to avoid |
|---|---|---|---|
| [Koillection](https://github.com/benjaminjonard/koillection) | MIT, active ([changelog](https://github.com/benjaminjonard/koillection/blob/1.9/CHANGELOG.md): 1.9.1, Nov 2026) | Item templates per collection; wishlist; CSV import with column mapping | Server pages only, nothing offline |
| [Tellico](https://tellico-project.org/) | GPL, active (4.3.2, Dec 2026) | Preset collection types with fields you can add; many metadata sources, each a separate adapter | Desktop app |
| [GCstar](https://gitlab.com/GCstar/GCstar), [Data Crow](https://sourceforge.net/projects/datacrow/) | GPL, maintenance | Field sets per item type | Scraping plugins that break when sites change |
| [DVinyl](https://github.com/Kyonew/Dvinyl) | MIT, Node + SQLite | Barcode scan, wishlist, one SQLite file, ZIP/JSON/CSV export | Nothing noted (closest to our stack) |
| [Homebox](https://github.com/sysadminsmedia/homebox) | Go + SQLite | Storage locations and tags; purchase date and price | Nothing noted |

No open-source tracker for anime figures was found (one search; not proof). The figure fields below are therefore our own.

**Data sources.**
- **MyFigureCollection is off limits for automation.** Its `robots.txt` refuses AI agents and crawlers, and no official API was found. Neither the app nor the AI agent fetches it. Tony may paste a link into the notes by hand.
- **No free barcode lookup without a key was confirmed** for Japanese figures and goods. UPCitemdb exists, but its limits and Japanese coverage are unconfirmed, and keys are ruled out during the trip.
- So **figures and goods are typed in by hand**. The JAN barcode is still scanned, to fill the field and to answer "Do I own this?" in a shop. NDL stays the source for books.

## 2. What an item is

Today `library_items` has `kind` (always `book`; a bare string, never checked), a JSON `attrs` column validated only by `BookAttrs` (`models.py`), `series`, `series_index`, `location`, `notes`, `acquired_at` and the statuses `owned`, `wishlist`, `lent`, `gone`. A row is "one physical copy of a book". `BookAttrs` drops unknown keys, so **step 2 must make `attrs` a model per kind** (a union on `kind` in `LibraryItemIn` and `LibraryItemOut`); otherwise figure fields would be lost on save.

### Kinds
- `book`: as now (manga, novels, art books with an ISBN).
- `figure`: scale figures, Nendoroid, figma, prize figures, garage kits.
- `goods`: everything else, with a `type`: acrylic stand, can badge, keychain, plush, shikishi, clear file, tapestry, Blu-ray/DVD, art book without ISBN, other.

### One row per variant
A row is **one variant you own**: one character of a blind-box series, one edition of a figure (the existing `edition` column: 限定版, a shop bonus version). `quantity` counts identical copies of that exact variant (two of the same can badge). Books stay one row per copy with `quantity` 1. To lend, sell or move one of several copies, the page splits it into its own row first, so `status`, `location` and `lent_to` stay per row; `price_paid` is divided in whole yen with the remainder on the first row, so the total stays exact. Copies bought at different prices or shops are separate rows; the page never merges rows.

### New columns (one migration, all optional, so bodies queued before the update still apply)
| Column | For | Why a column |
|---|---|---|
| `franchise` | all kinds (e.g. 葬送のフリーレン) | "everything I have from X" across kinds; grouped, and added to the full-text index |
| `jan` | figure, goods | "Do I own this?" by barcode. Indexed, **not unique** (variants and blind boxes share one); 8 or 13 digits with a valid check digit, else 422 (also on sync) |
| `quantity` | all, default 1 | identical copies |
| `price_paid`, `shop` | all | spend totals. `price_paid` is the total paid for the row, tax included, in yen |
| `release` | all | `2027-03` (month) or `2027-03-15` (day), validated; anything else ("2027 spring", "TBD") stays empty with a note, and no arrival reminder runs |

The full-text index (`fts.py`, an FTS5 table with fixed columns) gets `franchise` and the characters through a hand-written migration that rebuilds it; autogenerate must not touch it (AGENTS.md).

`series` and `series_index` keep their book meaning. A figure's product line (Nendoroid, POP UP PARADE) and number go in `attrs.line` and `attrs.line_number`, so `library_series_status` and the volume rules never mix figures into manga.

### Fields per kind in `attrs`
- **Both figure and goods:** `maker`, `characters` (list; the variant; empty for a box still sealed), `blind` (true when one package holds a random item), `set_of` (how many pieces a set holds, when the JAN is for a set), `condition` (new, opened, displayed, damaged), `event` and `prize` (一番くじ A賞, an arcade prize, a cafe collab, Comiket), `list_price`.
- **figure:** `line`, `line_number`, `scale` (`1/7`), `sculptor`, `size_mm`.
- **goods:** `type` (list above).
- **Preorders, any kind:** `ordered_at`, `deposit`, `deposit_paid_at`, `payment_due`, `paid_at`, `release_first` (the first release date given, kept when it slips), `remind_after` (a "still waiting" snooze).

The summary already reads every item in Python, so preorder dates in `attrs` need no column.

This is a small fixed core plus typed fields per kind, like Koillection's templates but fixed in code: one person, a phone, offline. User-defined fields would need a form builder and make the AI tools vague. A missing kind or field is added in code.

### Statuses: two new values
- `preordered`: ordered, not arrived. "Arrived" makes it `owned` and fills `acquired_at`.
- `cancelled`: a preorder that was dropped. Kept for the record, never counted as owned. Spend counts only its `price_paid`, so a lost deposit is entered there.

## 3. Screens

- **Tile:** counts per kind (today's counts become the Books count, so figures never inflate it), plus "2 preorders to check" and "1 payment due" when there are any.
- **Page:** a kind filter (All, Books, Figures, Goods) above the current list; group by franchise or by line. The book screens stay as they are under "Books".
- **Add:** the quick action becomes "Add" and the first question is the kind. Book: as now, with the NDL lookup. Figure or goods: scan or type the JAN, then the fields above. Scanner: 978/979 is a book, 45/49 is a JAN, anything else asks which kind. The scanner reads only 13 digits; an 8-digit JAN is typed.
- **Do I own this?** (shared rules in `api/tests/library/fixtures/check_owned.json`, ported by hand to `matching.ts`, per ADR 0017):
  - Books: unchanged. A plain question without a kind looks only at books, as today; this filter lands in step 2, before any figure can exist.
  - Which rows count: `owned`, `lent` and `preordered` (shown as "on order", like lent is shown). `wishlist` stays a separate hint as today; `gone` and `cancelled` never count.
  - A JAN that matches counting rows, none of them `blind` or a set: **owned**, always showing the matched row with its edition and release, so a re-release with the same JAN is visible.
  - If any row with that JAN is `blind`, or rows with that JAN have different `characters`: **maybe**, "same box; you have: Frieren, Fern". Never owned for a random package.
  - If the matched row is a set and the question is not, or the other way round: **maybe**.
  - No JAN match: the title rules. When both rows have `characters` and they differ, or a different goods `type`, the answer is maybe. Otherwise the title rules, which for figures and goods also need the same maker or line when both rows have one (goods often have neither). A different `edition` is maybe, never owned.
  - Works offline from the copy, as now.
- **Photos:** wanted, but a later step (section 5).

## 4. Attention items and the AI agent

All computed from the `range` that `summary()` is given, never the wall clock (authoring guide §4).
- **Did it arrive?** For a preorder with a release day: from 3 days after that day. With only a month: from 7 days after the month ends. "Still waiting" snoozes it for 14 days. A new release date (a slip) restarts the rule and keeps `release_first`; clearing the date ("delayed, TBD") stops it. It ends when the status changes.
- **Payment due:** from 3 days before `payment_due` until `paid_at` is set or the preorder is cancelled. After the date it says "overdue" and stays.
- **MCP tools:** `library_check_owned` gains optional `jan` and `kind` fields (it forbids unknown fields, so they are declared); a new `library_collection_stats` gives counts and spend by kind, franchise and year. `entries()` facts gain `kind`, `franchise` and `jan`. The descriptions stop saying only "book".

## 4a. Builder checklist (found in review)

- **Every place a field is copied one by one** gets the new columns: `LibraryItemIn`/`LibraryItemOut`, the list in `_upsert_item` (`routes.py`), `fromBody` (`items.ts`) and `toInput` (`lib.ts`, used as `fieldsOf` for every edit; missing it erases the fields on the first edit).
- **Old clients must not wipe new columns:** on update, assign a new column only if the body sent it (`model_fields_set`). An old app bundle or a body queued before the update then leaves them alone. On the device, rows copied before the update have no `quantity`: read it as 1.
- **`kind` is fixed after creation:** a body whose `kind` differs from the stored row is refused (422; on sync it becomes `refused`). Otherwise an old app bundle, which always sends `kind` "book" and book `attrs`, would turn a figure into a book and drop its fields. A new row takes `book`, `figure` or `goods`; an existing row keeps any older value it has.
- **`attrs` per kind:** and a model validator picks the attrs model by `kind` (a Pydantic discriminator cannot sit on a sibling field). The generated type becomes a union, so book code narrows on `kind`.
- **Statuses** touch: the `Status` literal (also the `?status=` filter), `STATUSES` and `STATUS_LABEL` in `lib.ts`, `_live` and `_status_verdict` in `matching.py` (its `.index()` must know every status), `HELD` in `matching.ts`, and `has_copy` (a cancelled preorder is not a copy).
- **Kind filter** in `_live`, `_live_items`, `has_copy`, `series_status`, `entries()` and the TS `checkOwned`: step 2, since sync could create a figure as soon as the server accepts one. The tile's counts become per kind in step 2 too.
- **FTS migration:** create the new table with `franchise` and `characters`, copy every row from the old `library_items_fts` (its text is already normalized and includes the lookup fallback, which SQL could not redo), leave the two new columns empty (every existing row is a book), then drop the old one. Never import `index_item`. The downgrade copies back the other way; `test_library_migration.py` runs it.
- **Release steps:** set `SCHEMA_HEAD` in `core/db.py` and run `make release-migrations`, or the app refuses to start. Update `_COLUMNS` and the insert in `fts.py`.
- **Numbers:** `quantity` and `price_paid` use `SqliteInt`, so the fuzzing test (`test_no_5xx.py`) stays green.
- **Fixtures:** the `check_owned.json` harnesses (Python and `matching.test.ts`) learn `jan`, `kind` and `attrs.blind`. The GET `check-owned` route gets `jan` and `kind` like the tool.
- **Tests that change on purpose:** `test_every_field_round_trips` in `test_library_routes.py` (its `kind: "magazine"` becomes a known kind, and the new keys join `FULL` and `EDITED`; step 2), the exact `facts` dict in `test_library_mcp.py` (step 4) and `name == "Library"` in `test_library_summary.py` (step 4). Everything else in the book tests stays unchanged.

## 5. Steps (one PR each, reviewed as before)

1. **These notes.**
2. **Data:** everything in section 4a except the fixtures' new JAN rules and the two test changes: migration, `attrs` per kind, the statuses, the kind filter, the tile counts per kind, `make api-client`. Done when: a figure and a goods item round-trip with every field online and through the offline queue, and every book test passes unchanged.
3. **Screens and scanning:** kind filter, the add flow per kind, JAN scanning, row splitting, "Do I own this?" with the JAN rules (fixture first). Done when: the fixture covers blind, set and single, re-release and each status, and gives the same answer on the server and offline.

   **As built (21 Dec 2026):**
   - The list takes `kind` (`book` also takes rows of an older kind) and the page filters All, Books, Figures, Goods; the default is All, which is today's list while only books exist. Figures and goods are grouped by franchise or by line (goods: by type).
   - A JAN names one product, so it is looked up among figures and goods together; the kind decides only the title rules. A JAN with no kind means figure or goods, never a book.
   - Set against single is read from the rows: one JAN that holds both a set (`set_of` above 1) and single pieces is "maybe". A scan cannot say whether the box is a set.
   - A title question for figures and goods can carry `maker`, `line`, `characters`, `goods_type` and `edition` (route and offline matcher; the sheet offers maker and characters). Different maker or line: another product, not even "maybe". Different characters, goods type or edition: "maybe".
   - A title question that hits a `blind` row, or a set row (`set_of` above 1), is "maybe", never owned: the name does not say which package or whether the set or a single piece is meant. The sheet has no way to say "the set", so maybe is the answer there.
   - Whether a JAN is shared (a blind row, or rows with different `characters`) looks at every row with that JAN, wishlist rows too; owning still counts only owned, lent and preordered rows, and a set-and-single mix is still judged among those only. An owned figure and a wish for another character on one JAN is "maybe", "Same box; you have: ...".
   - The sheet shows characters and maker for each matched figure or goods row; a "maybe" row's status chip reads "This one: Owned" so it is not mistaken for the answer. The figure and goods forms ask title, franchise, characters, status, quantity, price paid, shop and JAN first (and the preorder fields on order); everything else is under "More details", open when the row being edited has any of it filled. The list shows characters beside the edition.
   - Splitting a row needs a connection, like any edit of a row the server has; the new row copies every field.
   - `scripts/library_differential.py` checks `matching.py` against `matching.ts` on random libraries.
4. **Preorders and agent:** attention items, the preorder lines on the tile, MCP changes, the name "Ani Colle" (one test asserts the name "Library" and changes with it). Done when: summary tests at fixed times show each reminder starting and stopping on the right day.
5. **Photos:** made smaller on the phone (canvas, JPEG about 1600 px, no new dependency), stored under `DATA_DIR/photos/` and included in the nightly backup; offline, queued with a size cap.
6. **Export and spend:** CSV and JSON export (an escape hatch, as in DVinyl) and spend per year, franchise and kind. CSV import with column mapping, as in Koillection, only if Tony wants it.

Not planned: scraping shops or MyFigureCollection, a public share link, user-defined fields, currencies other than yen.

## 6. Decisions (recommendations, taken unless Tony says otherwise)

1. **Name:** shown as "Ani Colle"; the id, tables and routes stay `library`. Renaming later is one line.
2. **One plugin, not a second one:** plugins never import each other, and "Do I own this?" must see manga and goods together.
3. **One row per variant,** `quantity` for identical copies.
4. **Typed fields fixed in code,** no user-defined fields.
5. **Manual entry for figures and goods;** no MyFigureCollection, no keyed lookup service.
6. **Reminders:** arrival 3 days after a release day or 7 days after a release month, snooze 14 days; payment from 3 days before the due date.
7. **Photos after the first version,** so figures and goods can be used sooner.
