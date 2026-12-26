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

   **As built (21 Dec 2026):**
   - **Which day it is:** the summary has no time zone of its own, so "today" is the UTC date of the end of the range it is given. The reminders are in whole days, so a Tokyo phone sees them at most 9 hours late. `api/tests/library/test_library_preorders.py` runs the summary at fixed times.
   - **Did it arrive?** (`library-arrival-<id>`, `action="open"`, `due` is the day it starts): status `preordered`, a figure or goods row, a valid `release`. It starts 3 days after a release day, or 7 days after the last day of a release month (March 2027: 7 April), and keeps showing. `remind_after` holds it back until that day (the day itself shows it again); it never brings it earlier than the rule. An empty or unreadable `release` ("2027 spring" cannot be stored, but an old row may hold anything) gives no reminder. It ends when the status changes, or the row is deleted.
   - **A slip restarts it.** The server only reads the current `release`, so the form does the restart when it saves: moving or clearing a release of a preordered item copies the old one to `release_first` (only if that is empty, so the first date given stays) and drops `remind_after`. Filling in the day of a month already given (2027-03 to 2027-03-15) is not a slip. An edit that names `release_first` or `remind_after` itself wins.
   - **Payment due** (`library-payment-<id>`): from 3 days before `payment_due`, until `paid_at` is set. After the date the title says "overdue" and it stays. It runs for a `preordered`, `owned` or `lent` row, so an item that has arrived but was never marked paid still asks; `cancelled`, `gone` and a wish do not. The date can be edited only while the status is "on order" (the form hides the preorder fields otherwise), so "Paid" is also offered on an owned item with an unpaid `payment_due`.
   - **Each opens the library page**, as the "lent" item does: the contract has no link to one item, and changing it was not part of this step. The title names the item, and the phone page has an "On order" button that lists only preorders (the desktop page has the Status filter).
   - **The one-tap answers** are on the figure and goods detail: "Arrived" (status owned, `acquired_at` today on the device's clock), "Still waiting" (`remind_after` today + 14 days), "Paid" (`paid_at` today). Each is one edit of the row as it is now (`editRow`), so they follow the rules of any edit: a row the server has needs a connection, and says so; a row still waiting in the queue is changed there, with no second write. They are disabled while the form has unsaved changes.
   - **A preordered book has no reminders.** Preorder keys exist only on figure and goods `attrs`; `BookAttrs` drops them, so a book has no snooze or payment date. It is still "on order" in "Do I own this?" and in the tile's count.
   - **Tile:** Books, Figures and Goods, each with its owned count and, in small print, wishlist, lent and on order when above zero; then "N preorders to check" and "N payments due" when nonzero. The summary adds `preorders_to_check` and `payments_due` (rows, not copies). The three flat keys `owned`, `wishlist`, `lent` stay as they were, books only.
   - **MCP:** `library_check_owned` takes `jan` and `kind` (book, figure, goods). A JAN alone, or a kind of figure or goods with a title, asks about figures and goods like the route does. It refuses what would only read as "you own nothing": a bad JAN, a figure question with no JAN or title, a book's argument (isbn, creator, series, volume) next to a figure kind, and a JAN with a book. `library_collection_stats` (optional `kind`) gives owned, on order and wanted copies and yen spent: in total, by kind, by franchise (most spent first, at most 50, the rest counted in `franchises_not_shown`) and by year (acquired, else ordered, else added). Spend is the `price_paid` of every row that was owned, lent, ordered, gone or cancelled (a lost deposit); wishes are not counted; a row's price is its total, whatever its quantity. `unpriced` counts the rows with no price, so the spend is a minimum. Counts never include cancelled or gone rows.
   - **`entries()` now lists figures and goods too** (it listed books only since step 2), and every fact carries `kind`, `franchise` and `jan`. The facts class is `ItemFacts`. The check-owned items use the same facts.
   - **Issue #27:** when a question carries a JAN that is valid and no row has it, a row whose own JAN is known and differs is "maybe" by title, never "owned". A row with no JAN says nothing against the question. Fixture `JAN and title together` first (red on both ports), then `matching.py` and `matching.ts`.
   - **A row with no characters** stays "owned" for a question that names characters, as the spec had it: a bare row (a sealed box, or one entered quickly) is still the product by title and maker, and making it "maybe" would make every quick entry doubtful. Rows that name characters which differ are "maybe". Pinned in the fixture (`characters: a row with none recorded is owned...`).
   - **The name shown** is "Ani Colle" (`ServerPlugin.name`, the page heading, the quick action labels). The tests that asserted "Library" and the e2e selectors changed with it.
   - `scripts/library_differential.py` now also draws dense libraries (two titles, three JANs, many blind boxes, sets and shared JANs; questions that carry a JAN and a title), as many as the random ones.
5. **Photos:** made smaller on the phone (canvas, JPEG about 1600 px, no new dependency), stored under `DATA_DIR/photos/` and included in the nightly backup; offline, queued with a size cap.

   **As built, online part (21 Dec 2026).** The offline queue for photos and the nightly backup of `photos/` are separate steps.
   - **Storage:** `DATA_DIR/photos/`, flat, `<sha256 of the bytes>.<jpg|png|webp>` (`photos.py`). A file is written to a temporary name in the same folder, flushed (`fsync`) and renamed, so it appears whole or not at all, and is never changed again. The same bytes uploaded twice, for one item or two, are one file with two rows. **Files are never deleted:** a delete only marks the row deleted. Several rows may share a file, a deleted item can be restored with its photos, and a backup that copies the folder must not see files vanish; the cost is a few kilobytes-to-megabytes of orphans, and `OPERATIONS.md` says how to clear them by hand. (Counting references and deleting at zero was the alternative; it needs a lock against a concurrent upload of the same bytes for a gain of disk space only.)
   - **Table `library_photos`:** `id`, `item_id` (no foreign key, like the join rows), `file`, `content_type`, `width`, `height`, `bytes`, `sort_order`, `created_at`, `updated_at`, `deleted_at`. Photos are not part of the item's body, `/changes` or the offline copy; a full-body `PUT` of an item cannot touch them. `GET /photos` lists the live photos of live items, `?item_id=` one item's.
   - **Routes** (all under `/api/library`, session cookie, and `X-Lifeboard-CSRF` on the writes): `POST /items/{id}/photos` (multipart, one field `file`; 201 with the photo), `GET /photos`, `GET /photos/{id}` (the image), `DELETE /photos/{id}` (204, also when already deleted), `PUT /items/{id}/photos/order` (`{photo_ids}`, every live photo of the item once, first one first; the page's "Make first"). Photos are listed by `sort_order`; a new one goes last.
   - **What the server checks (`photos.sniff`, standard library only):** at most 8 MB (413; `Content-Length` is required and checked before the body is read, so a 2 GB upload is refused unread; and the read stops at the cap); at most 20 live photos per item (409; a deleted one frees a place); the type comes from the bytes, never from the file name or the declared type: JPEG (SOI, a start-of-frame with the size, a scan and an end marker), PNG (signature, every chunk's CRC, `IHDR` first, `IDAT`, `IEND` last with nothing after it) or WebP (RIFF size, `VP8`, `VP8L` or `VP8X`). SVG, HTML, GIF and anything else are 422, as are zero bytes, a valid header on garbage and a cut file. Width and height are read from the header and must be 1 to 10000 each and 50 million pixels at most. An unknown or deleted item is 404. The stored `content_type` is the one found in the bytes.
   - **Serving** `GET /photos/{id}`: the session is needed like for any route (an `<img>` sends the cookie). The path is built from the stored file name only after it matches `<64 hex>.<jpg|png|webp>`; nothing of the request reaches the file system. Headers: `Content-Type` of the stored type, `X-Content-Type-Options: nosniff`, `Content-Disposition: inline`, `Cache-Control: private, max-age=86400` and an `ETag` (the hash), so a repeat is a 304. A deleted photo, or a row whose file is missing, is 404.
   - **On the device (`photos.ts`):** the file is decoded with `createImageBitmap(file, {imageOrientation: "from-image"})` (the camera's rotation is applied there; a browser that rejects the option is asked again without it), drawn on a canvas so the long side is at most 1600 px (never enlarged), on a white background (a transparent PNG does not turn black), and written as a JPEG at quality 0.85. That also drops the EXIF block, GPS position included. A file the browser cannot decode (a HEIC the browser lacks) says so and is not sent.
   - **Screens:** a "Photos" strip on the detail of every kind (desktop drawer and phone panel): thumbnails, **Add photo** (a file chooser, several files at once), **Take photo** (phone only, `capture="environment"`), a viewer on tap with Previous, Next, **Make first** and **Delete photo** (after a confirmation), and a thumbnail beside the title in the lists (the first photo; in the cover grid it replaces the NDL cover). A thumbnail is the resized photo itself, loaded lazily and cached a day; there are no server-made thumbnails.
   - **Offline:** in the online part photos needed a connection; the offline part below replaces that.
   - **Export:** each item in the JSON has `photos` (id, `file`, type, size, `sort_order`, dates; deleted ones only with `include_deleted`), also on a damaged row. `version` stays 1. The CSV is unchanged.
   - **Not in the summary or MCP tools;** `entries()` is unchanged.

   **As built, offline part (26 Dec 2026).**
   - **Where a photo waits:** a photo chosen without a connection, one whose upload gets no answer or a 5xx, and one added to an item that is itself still in the offline queue (the server has no row for it) are resized as before and then kept in the device's `lifeboard` IndexedDB, in a new store `files` (database version 2; the upgrade only adds the store). The entry holds the id, the item id, the type and the bytes of the JPEG. It is stored as an `ArrayBuffer` and made a `Blob` again on reading: every browser stores that the same way, and a test environment's `Blob` does not survive the structured clone. The generic store (`queueFile`, `listFiles`, `removeFile`, `refuseFile`, `countFiles`) lives in `api-client/src/offline.ts` because signing out must see it; what to send, when and what to say lives in the plugin (`web/plugins/library/src/photo-queue.ts`, `sync.ts`). No plugin contract file changed.
   - **Idempotent upload:** the device picks the photo id (a UUID) and sends it as the form field `id`, the same on every try. `POST /items/{id}/photos` without `id` is as before (201, new id). With `id`: a new one is 201 with that id; the same id, the same item and the same bytes answers **200** with the photo that is already there and adds nothing (also when it has been deleted since: it is not brought back); the same id with other bytes, or for another item, is **409**; a value that is not a UUID is 422. The check runs before the 20-photo cap, so a retry that arrives when the item is full still succeeds. An unknown or deleted item is 404 first.
   - **The strip:** a waiting photo shows with its own preview (an object URL of the stored bytes) and "Waiting to send", after the photos the server has. A photo the server refused shows "Not sent." and the server's reason. **Remove** (after a confirmation) deletes it from the device. A photo is never dropped by itself: only a successful upload or the user's Remove takes it out.
   - **Sending:** the Library's `pullOffline` is now `syncLibrary`: it sends the waiting photos, then pulls the copy, so the shell's own triggers (start-up, sign-in, `online`, focus, the queue changing, the retry timer) send photos too, always after the shell has sent the item queue in the same round. Photos go oldest first, one request each (60 second timeout). A photo whose item is still in the item queue is skipped and asks for another round (a refused item entry does not ask: nothing helps until the user acts; an item entry that lost to a newer row counts as sent, the server has the row). 200 or 201: the photo leaves the queue. No answer, timeout, 5xx, 408 or 429: it stays and the round is retried by the shell's timer (5 s, doubling to 60 s). 401: everything stays, the round stops, sign-in sends again. Any other 4xx (the cap of 20 per item as 409, 404 for a deleted or unknown item, 413, 422): the photo stays, marked with the reason, and is not sent again by itself.
   - **Limits on the device:** at most 20 waiting photos and 50 MB (50 x 1024 x 1024 bytes) in all, checked inside the transaction that stores the photo. Past that the photo is refused with "20 photos are already waiting on this device..." or "...take about 50 MB...", naming what to do. A refused photo still counts toward the device limit until removed, and does not count toward an item's 20 (the server took no place for it); waiting photos that are not refused do count toward the item's 20, so the strip stops offering "Add photo" at 20.
   - **Signing out** counts waiting photos with the unsent writes in its warning ("N unsent changes exist only on this device and will be lost") and clears them with everything else. An ended session keeps them, like the queue; they are sent after the next sign-in.
   - **Not done:** waiting photos are not in the Sync screen, the unsent badge or the sign-in screen's count (only the sign-out warning counts them); they show in the item's strip. "Make first" and the viewer work on photos the server has only. Reordering waiting photos is not possible; they arrive in the order they were chosen.
6. **Export and spend:** CSV and JSON export (an escape hatch, as in DVinyl) and spend per year, franchise and kind. CSV import with column mapping, as in Koillection, only if Tony wants it.

   **As built (21 Dec 2026), without the CSV import:**
   - **`GET /api/library/export?format=csv|json`** (default `json`; `include_deleted=1` adds the rows marked deleted, and deleted collections). It is an ordinary `/api` route: a session cookie is needed (401 without), and it only reads. The file is named `ani-colle-YYYY-MM-DD.csv` or `.json` (the UTC date) in `Content-Disposition`, with `Cache-Control: no-store`. The OpenAPI schema documents the JSON shape (`LibraryExport`) and the `text/csv` alternative on the same 200 answer; the route returns a plain `Response`, so the shape is the documentation, not a check on the CSV.
   - **JSON** (`LibraryExport`, `export.py`): `version` (1; it changes only when a field is removed or changes meaning, never for a new field), `exported_at`, `include_deleted`, `items` and `collections`. Each item is the API's `LibraryItemOut` (every column, `attrs` with every key of its kind and empty ones null, the looked-up `metadata`) plus `damaged: false` and `stored_attrs`: the attrs column exactly as stored, so a key or value the model drops or re-types is still in the file. A row the item model rejects (written around the API: creators not a list of objects, `collection_ids` not a list of strings, and so on) is not left out and does not make the export fail: it comes as `{"damaged": true, "id", "raw"}`, where `raw` has every stored column as stored (JSON-safe; the lookup is under `metadata`). New fields do not change `version`, which stays 1. Items are ordered by `created_at`, then `id`. Collections are by `sort_order`, then name. Unicode is written as is, indented.
   - **CSV:** one row per item, UTF-8 with a byte order mark (Excel then reads Japanese text), rows end CRLF. Columns are fixed in code (`COLUMNS` in `export.py`): the core columns (`id` to `deleted_at`; `creators` is the names, `collections` the collection names, not ids), then `attrs.<key>` for every key of any kind (book, figure, goods, in that order), so a column of another kind is empty. A list is joined with " / ", a boolean is `true` or `false`, dates are ISO. `metadata` and `collection_ids` are in the JSON only. A last column `damaged` is `true` for a damaged row, whose cells are filled from `raw` as far as they make sense (an odd list is written as its text). A cell whose text starts with `=`, `+`, `-`, `@`, a tab, a carriage return, a line feed or the full-width `＝ ＋ － ＠` gets a single quote in front (CSV injection); that includes a note that starts with "- ". The JSON is not quoted.
   - **Memory:** the whole library is built in memory. A test with 6000 rows exports both formats without a 5xx; a personal collection is nowhere near that, so there is no streaming.
   - **`GET /api/library/stats?kind=`** returns the same `CollectionStats` as the MCP tool `library_collection_stats`, from the same function (`stats.collection_stats`). A test compares the two over random libraries (all statuses and kinds, odd dates, more than 50 franchises).
   - **Spend** is a view of the page, on desktop and phone: the buttons Items and Spend above the list. It shows the total, the rows by year (newest first), by franchise (most spent first, at most 50, with "N more franchises are not shown") and by kind, each with yen spent, copies owned and on order, and the note "N items have no price and are not counted" (rows, as `unpriced` counts them). Offline it says "Spend needs a connection to the server."; it is not computed from the offline copy, so there is no second implementation to keep equal to the server's.
   - **Download CSV** and **Download JSON** are plain links on the page (the list and the Spend view), so the browser saves the file with its cookie. The service worker never touches `/api`. They need a connection. A click first asks `GET /api/plugins` (cheap, needs a session): on a 401 the page says "Your session has expired. Sign in again, then download." and does not follow the link (otherwise the browser would cancel the download silently); with no connection it says the download needs one; otherwise it follows the link.
   - **Not built:** the CSV import.

Not planned: scraping shops or MyFigureCollection, a public share link, user-defined fields, currencies other than yen.

## 6. Decisions (recommendations, taken unless Tony says otherwise)

1. **Name:** shown as "Ani Colle"; the id, tables and routes stay `library`. Renaming later is one line.
2. **One plugin, not a second one:** plugins never import each other, and "Do I own this?" must see manga and goods together.
3. **One row per variant,** `quantity` for identical copies.
4. **Typed fields fixed in code,** no user-defined fields.
5. **Manual entry for figures and goods;** no MyFigureCollection, no keyed lookup service.
6. **Reminders:** arrival 3 days after a release day or 7 days after a release month, snooze 14 days; payment from 3 days before the due date.
7. **Photos after the first version,** so figures and goods can be used sooner.
