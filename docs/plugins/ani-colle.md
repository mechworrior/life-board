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
A row is **one variant you own**: one character of a blind-box series, one edition of a figure. `quantity` counts identical copies of that exact variant (two of the same can badge). Books stay one row per copy with `quantity` 1. To lend, sell or move one of several copies, the page splits it into its own row first, so `status`, `location` and `lent_to` stay per row.

### New columns (one migration, all optional, so bodies queued before the update still apply)
| Column | For | Why a column |
|---|---|---|
| `franchise` | all kinds (e.g. 葬送のフリーレン) | "everything I have from X" across kinds; grouped, and added to the full-text index |
| `jan` | figure, goods | "Do I own this?" by barcode. Indexed, **not unique** (variants and blind boxes share one); 8 or 13 digits |
| `quantity` | all, default 1 | identical copies |
| `price_paid`, `shop` | all | spend totals. `price_paid` is the total paid for the row, tax included, in yen |
| `release` | all | `2027-03` (month) or `2027-03-15` (day); preorders need it |

The full-text index (`fts.py`, an FTS5 table with fixed columns) gets `franchise` and the characters through a hand-written migration that rebuilds it; autogenerate must not touch it (AGENTS.md).

`series` and `series_index` keep their book meaning. A figure's product line (Nendoroid, POP UP PARADE) and number go in `attrs.line` and `attrs.line_number`, so `library_series_status` and the volume rules never mix figures into manga.

### Fields per kind in `attrs`
- **Both figure and goods:** `maker`, `characters` (list; the variant), `blind` (true when one package holds a random item), `edition` (限定版, a shop bonus version), `condition` (new, opened, displayed, damaged), `event` and `prize` (一番くじ A賞, an arcade prize, a cafe collab, Comiket), `list_price`.
- **figure:** `line`, `line_number`, `scale` (`1/7`), `sculptor`, `size_mm`.
- **goods:** `type` (list above).
- **Preorders, any kind:** `ordered_at`, `deposit`, `payment_due`, `paid_at`, `release_first` (the first release date given, kept when it slips), `remind_after` (a "still waiting" snooze).

The summary already reads every item in Python, so preorder dates in `attrs` need no column.

This is a small fixed core plus typed fields per kind, like Koillection's templates but fixed in code: one person, a phone, offline. User-defined fields would need a form builder and make the AI tools vague. A missing kind or field is added in code.

### Statuses: two new values
- `preordered`: ordered, not arrived. "Arrived" makes it `owned` and fills `acquired_at`.
- `cancelled`: a preorder that was dropped. Kept for the record, never counted as owned or in spend.

## 3. Screens

- **Tile:** counts per kind (today's counts become the Books count, so figures never inflate it), plus "2 preorders to check" and "1 payment due" when there are any.
- **Page:** a kind filter (All, Books, Figures, Goods) above the current list; group by franchise or by line. The book screens stay as they are under "Books".
- **Add:** the quick action becomes "Add" and the first question is the kind. Book: as now, with the NDL lookup. Figure or goods: scan or type the JAN, then the fields above. Scanner: 978/979 is a book, 45/49 is a JAN, anything else asks which kind. The scanner reads only 13 digits; an 8-digit JAN is typed.
- **Do I own this?** (shared rules in `api/tests/library/fixtures/check_owned.json`, ported by hand to `matching.ts`, per ADR 0017):
  - Books: unchanged. A plain question without a kind looks only at books, as today.
  - A JAN that matches a row that is not `blind`: **owned**, showing the variant.
  - A JAN that matches a `blind` row: **maybe**, "same box; you have: Frieren, Fern". The answer never says owned for a random package.
  - No JAN match: the title rules, which for figures and goods also need the same maker or line. A different `edition` is maybe, never owned.
  - Works offline from the copy, as now.
- **Photos:** wanted, but a later step (section 5).

## 4. Attention items and the AI agent

All computed from the `range` that `summary()` is given, never the wall clock (authoring guide §4).
- **Did it arrive?** For a preorder with a release day: from 3 days after that day. With only a month: from 7 days after the month ends. "Still waiting" snoozes it for 14 days. A new release date (a slip) restarts the rule and keeps `release_first`.
- **Payment due:** from 3 days before `payment_due` until `paid_at` is set or the preorder is cancelled. After the date it says "overdue" and stays.
- **MCP tools:** `library_check_owned` gains optional `jan` and `kind` fields (it forbids unknown fields, so they are declared); a new `library_collection_stats` gives counts and spend by kind, franchise and year. `entries()` facts gain `kind`, `franchise` and `jan`. The descriptions stop saying only "book".

## 5. Steps (one PR each, reviewed as before)

1. **These notes.**
2. **Data:** migration (new columns, FTS rebuild, `SCHEMA_HEAD`, `make release-migrations`), the per-kind `attrs` union, the two statuses, the new fields in `_upsert_item`, `fromBody` in `items.ts`, the offline search list and the status labels, `make api-client`. Done when: a figure and a goods item round-trip with every field online and through the offline queue, and every book test passes unchanged.
3. **Screens and scanning:** kind filter, the add flow per kind, JAN scanning, row splitting, "Do I own this?" with the JAN rules (fixture first). Done when: a blind-box JAN answers maybe and a normal JAN answers owned, offline, with the server and device giving the same answer for the whole fixture.
4. **Preorders, tile and agent:** attention items, per-kind tile, MCP changes, the name "Ani Colle" (one test asserts the name "Library" and changes with it). Done when: summary tests at fixed times show each reminder starting and stopping on the right day.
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
