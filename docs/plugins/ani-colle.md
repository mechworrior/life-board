# Ani Colle: design notes

Tony's request (21 Dec 2026): grow the Library beyond manga into a figure and goods collection, taking hints from open-source collection managers. Working name **Ani Colle**; the name can change later. Facts about the code were checked on 21 Dec 2026 against `main` at `268971c`.

**In short:** Ani Colle is the Library with two more kinds of item, `figure` and `goods`. Manga and books keep working exactly as now. The plugin id stays `library`, so no table, route or offline copy is renamed; only the name shown on screen changes. One migration adds a few columns. No contract change and no new dependency.

## 1. What other collection managers do

Read on 21 Dec 2026, public pages only.

| Project | Licence, state | Idea worth taking | What to avoid |
|---|---|---|---|
| [Koillection](https://github.com/benjaminjonard/koillection) | MIT, active (1.9.1, Nov 2026) | Item templates per collection; wishlist; CSV import with column mapping | Server pages only, nothing offline |
| [Tellico](https://tellico-project.org/) | GPL, active (4.3.2, Dec 2026) | Preset collection types with fields you can add; many metadata sources, each a separate adapter | Desktop app |
| [GCstar](https://gitlab.com/GCstar/GCstar), [Data Crow](https://sourceforge.net/projects/datacrow/) | GPL, maintenance | Field sets per item type | Scraping plugins that break when sites change |
| [DVinyl](https://github.com/Kyonew/Dvinyl) | MIT, Node + SQLite | Barcode scan, wishlist, custom types, one SQLite file, ZIP/JSON/CSV export | Nothing noted (closest to our stack) |
| [Homebox](https://github.com/sysadminsmedia/homebox) | Go + SQLite | Nested storage places; purchase date and price | Nothing noted |

No open-source tracker for anime figures was found (one search; not proof). The figure fields below are therefore our own.

**Data sources.**
- **MyFigureCollection is off limits for automation.** Its `robots.txt` refuses AI agents and crawlers, and no official API was found. Neither the app nor the AI agent fetches it. Tony may paste a link into the notes by hand.
- **No free barcode lookup without a key was confirmed** for Japanese figures and goods. UPCitemdb exists, but its limits and Japanese coverage are unconfirmed, and keys are ruled out during the trip.
- So **figures and goods are typed in by hand**. The JAN barcode is still scanned, to fill the field and to answer "Do I own this?" in a shop. NDL stays the source for books.

## 2. What an item is

The table `library_items` already has `kind` (always `book` today), a JSON `attrs` checked by a Pydantic model per kind, `series`, `series_index`, `location`, `notes`, `acquired_at` and the statuses `owned`, `wishlist`, `lent`, `gone`. Ani Colle builds on that.

### Kinds
- `book`: as now (manga, novels, art books with an ISBN).
- `figure`: scale figures, Nendoroid, figma, prize figures, garage kits.
- `goods`: everything else, with a `type`: acrylic stand, can badge, keychain, plush, shikishi, clear file, tapestry, Blu-ray/DVD, art book without ISBN, other.

### New columns (one migration, all optional)
| Column | For | Why a column and not `attrs` |
|---|---|---|
| `franchise` | all kinds (e.g. 葬送のフリーレン) | "everything I have from X" across manga, figures and goods; searched and grouped |
| `jan` | figure, goods | indexed, for "Do I own this?" by barcode |
| `quantity` | all, default 1 | goods often come in duplicates (blind boxes) |
| `price_paid`, `shop` | all | spend totals; books gain them too |
| `release` | all | a month (`2027-03`) or a day; preorders need it |

`series` keeps its meaning for books (the manga series). For a figure or goods, `series` is the product line (Nendoroid, POP UP PARADE) and `series_index` its number (Nendoroid 2345), so "which Nendoroids do I have" reuses the series code.

### Fields per kind in `attrs`
- **figure:** `maker`, `characters` (list), `scale` (`1/7`), `sculptor`, `list_price`, `size_mm`, `edition` (e.g. 限定版, a bonus version), `opened` (boxed or displayed).
- **goods:** `type` (list above), `maker`, `characters`, `list_price`, `event` (where it came from: a cafe collab, Comiket, an 一番くじ prize).

This is a small fixed core plus typed extra fields per kind, like Koillection's templates but fixed in code: one person, a phone, offline. User-defined fields would need a form builder and make the AI tools vague. If a kind is missing, it is added in code.

### Status: one new value
`preordered`, with `release` and an optional `attrs.payment_due` (a date). The existing statuses keep their meaning. A preorder becomes `owned` with one tap ("Arrived"), which fills `acquired_at`.

## 3. Screens

- **Tile:** counts per kind, plus "2 preorders arrive this month" and "1 payment due by 25 Dec" when there are any.
- **Page:** a kind filter (All, Books, Figures, Goods) above the current list; group by franchise or by series/line. The current book screens stay as they are under "Books".
- **Add:** the first question is the kind. Book: as now, with the NDL lookup. Figure or goods: scan the JAN (the scanner already reads EAN-13; a code starting 978/979 is a book, anything else is a JAN) or type it, then the fields above.
- **Do I own this?** accepts a JAN: the exact JAN means owned; otherwise the same title rules as books (an exact title with the same franchise is owned, a similar one is maybe). Works offline from the copy, as now.
- **Photos:** wanted, but a later step (section 5).

## 4. Attention items and the AI agent

- **Preorder releases:** an attention item when a preorder's release month (or day) has come and it is still `preordered`: "Did it arrive?", opening the item.
- **Payment due:** an attention item from 3 days before `payment_due` until it is paid (the status changes, or the date is cleared).
- **MCP tools:** `library_check_owned` takes an optional `jan` and `kind`; a new `library_collection_stats` gives counts and spend by kind, franchise and year. The descriptions stop saying only "book".

## 5. Steps (one PR each, reviewed as before)

1. **These notes.**
2. **Figures and goods:** migration, kinds, fields, preorder status and its attention items, JAN in scan and "Do I own this?", kind filter, MCP changes, name shown as "Ani Colle". Done when: a figure and a goods item can be added, corrected and found offline; a preorder raises its attention items on the right days in summary tests; a JAN scan answers owned or not owned offline; every book test still passes unchanged.
3. **Photos:** one or more per item, made smaller on the phone (canvas, JPEG about 1600 px, no new dependency), stored under `DATA_DIR/photos/` and included in the nightly backup. Offline: queued like any write, with a size cap.
4. **Export and spend:** CSV and JSON export of the whole collection (an escape hatch, as in DVinyl), and spend per year, franchise and kind on the page. CSV import with column mapping, as in Koillection, only if Tony wants it.

Not planned: scraping shops or MyFigureCollection, a public share link, user-defined fields.

## 6. Decisions (recommendations, taken unless Tony says otherwise)

1. **Name:** shown as "Ani Colle"; the id, tables and routes stay `library`. Renaming later is one line.
2. **One plugin, not a second one:** plugins never import each other, and "Do I own this?" must see manga and goods together.
3. **Typed fields fixed in code,** no user-defined fields.
4. **Manual entry for figures and goods;** no MyFigureCollection, no keyed lookup service.
5. **Payment reminders start 3 days before the due date.**
6. **Photos after the first version,** so figures and goods can be used sooner.
