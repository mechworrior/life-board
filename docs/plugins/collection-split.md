# Collection split: design notes

Tony's request (voice, 26 Dec 2026): split Ani Colle in two. The Library goes back to manga and books only. A separate Collection app holds figures and goods. The two are joined by **franchises**, and each keeps its own spending page. These notes are for Tony to approve; nothing is built. Facts about the code were checked on 26 Dec 2026 against `main` at `3e1fbef`. The design they change is [ani-colle.md](ani-colle.md), which is fully built.

**In short:** a new plugin `collection` takes over every `figure` and `goods` row, with their photos, preorders, JAN matching, export and spend page. `library` keeps its id, tables and routes and holds books only, as before Ani Colle. One migration copies the rows (same ids) into `collection_*` tables and removes them from `library_*`. Photo files stay where they are. A franchise is a **name**, kept on each row as today and compared through one shared normaliser. The page "everything I own from this franchise" needs a small, optional addition to the plugin contract, because plugins may not read each other. That addition, and a rule for writes still queued on the phone, are the two things Tony has to approve. No new dependency.

## 1. What other apps do

- **Koillection** ([GitHub](https://github.com/benjaminjonard/koillection)) keeps separate collections and links items across them with free **tags**; a tag page lists every item with it, whatever the collection. That is the franchise page below, with the franchise name as the tag.
- **Tellico** ([site](https://tellico-project.org/)) has one file per collection type (books, figures...) and no links between files. That is the weak point we avoid: "everything from Frieren" is the reason for the split to keep a join.
- **Homebox** ([GitHub](https://github.com/sysadminsmedia/homebox)) uses labels across locations, the same idea as Koillection's tags.

None of them shares a master list of names with offline creation. A shared text key, as tags are, is what they do.

## 2. What moves where

| | Library (`library`) | Collection (`collection`, new) |
|---|---|---|
| Rows | `kind = book` (and any older kind, which reads as book) | `kind = figure` and `goods` |
| Opens to | books only; no kind filter | figures and goods; filter All, Figures, Goods |
| Add | "Add book", NDL lookup, ISBN scan | "Add figure or goods", JAN scan |
| Do I own this? | ISBN and title rules for books | JAN, blind box, set and title rules for figures and goods |
| Preorders | none (a preordered book is still "on order", no reminders, as today) | arrival and payment reminders, as built |
| Photos | yes (books keep theirs) | yes |
| Spend page | books | figures and goods |
| Export | `library-YYYY-MM-DD.csv/json`, books | `collection-YYYY-MM-DD.csv/json` |
| Lists (`library_collections`) | lists that hold books | lists that hold figures or goods (see 4.4) |
| MCP | `library_check_owned` (books), `library_series_status`, `library_stats` | `collection_check_owned`, `collection_stats` |
| Name on screen | "Library" | "Collection" (question 1) |

**Keep the id `library` for manga.** Renaming it would rename tables, routes, the offline copy, the photo URLs and every queued body for no gain. The new plugin gets a new id; its tables start with `collection_` (the registry checks the prefix, `api/lifeboard/core/registry.py`).

**Code is moved, not copied.** Plugins may not import each other (`api/tests/test_architecture.py`, `web/shell/src/architecture.test.ts`, Biome). Everything figure- or goods-only moves from `library` to `collection` and is deleted from `library`: the figure and goods `attrs` models, preorder reminders, JAN rules in `matching.py` and `matching.ts`, `AddCollectible.tsx`, `CollectibleDetail.tsx`, `CollectibleFields.tsx`, `collectible.ts`, the kind filter. What both need moves to shared code that plugins may import, not into one plugin:

| Shared piece | Today | Moves to |
|---|---|---|
| Photo storage and checks (`photos.py`: `sniff`, `store`, `path_of`) | `library` | `api/lifeboard/core/photos.py` |
| Title and JAN normalising (`normalize.py`) | `library` | `api/lifeboard/core/normalize.py` |
| Photo resizing (`photos.ts`) and the queue for waiting photos | `library` plus `api-client/src/offline.ts` | `web/api-client/src/photos.ts` (the generic store is already in `offline.ts`) |
| Barcode scanner (`BarcodeScanner.tsx`, `decoder.ts`, `ean13.ts`) | `library` | `web/api-client/src/` beside `ui.tsx` |
| CSV writing with the injection guard (`export.py`) | `library` | `api/lifeboard/core/csv_export.py` |

This is the same pattern as `core/writes.py` and `api-client/src/rows.ts`, which Food and Fitness share. None of these files is a contract file.

## 3. Franchises

### 3.1 Where they live: three options

| Option | How | Good | Bad |
|---|---|---|---|
| A. Shared core table `core_franchise` | One row per franchise; items store `franchise_id` | One rename renames it everywhere; one list to choose from | Offline: a franchise typed on the phone must be created first, but `POST /api/sync` only routes to plugins (ADR 0017), so the core needs its own queue kind and offline copy. Two writes per new item. A core table for one domain idea. |
| B. One plugin owns them (Library) | Collection stores Library's ids | One list | An anime-only franchise has no manga: Collection would have to write Library's table, which isolation forbids |
| C. **A name on each row, compared by key** | Each plugin keeps its own `franchise` text, as both have today; `core/franchise.py` gives `franchise_key(name)` (NFKC, case folded, spaces collapsed, the same rule as title normalising) | No new table, no migration of the column, works offline (it is a field of the row), no cross-plugin write | A rename touches each app separately; two spellings are two franchises until one is renamed |

**Recommendation: C.** It is what tags do in Koillection, it costs nothing offline, and the column already exists and is filled. The weak points are small for one user: each app offers the franchise names it already has as you type (from its own offline copy), and the franchise page has a "Rename" that renames in both apps (one call per app, each through its own route). Spellings in two scripts (葬送のフリーレン and "Frieren") stay two franchises unless Tony wants aliases (question 3).

**Books with no franchise.** Most manga have a `series` and no `franchise`. For the franchise page only, a book with an empty franchise counts under its series name. Nothing is written; filling the field stays a choice (question 4).

### 3.2 The franchise page needs a contract addition

"Click a franchise, see everything owned across both apps" means something must read both plugins. Plugins may not read each other, so it must be the core or the shell. Today the core reads plugins only through `summary()`, `entries()` and the MCP tools (`api/lifeboard/core/plugin.py`).

| Option | Verdict |
|---|---|
| Each plugin page calls the other's route through `@lifeboard/api-client` | Passes the import tests but breaks their intent, and breaks when plugins move to their own repos (Tony's plan). Rejected. |
| Reuse `entries()`: core route searches each plugin with the franchise as `q` | `q` is free text, so it also hits titles and notes; `Entry.data` is untyped, so the shell would rely on each plugin's private shape. Rejected. |
| **New optional, read-only hook** | Recommended. |

**Proposed contract addition** (a new ADR, proposed until Tony approves; `api/lifeboard/core/plugin.py` only):

```python
class FranchiseCount(BaseModel):
    key: str        # franchise_key(name)
    name: str       # the spelling most rows use
    count: int      # live rows that count as held: owned, lent, on order

@runtime_checkable
class HasFranchises(Protocol):
    async def franchises(self, ctx: Ctx) -> list[FranchiseCount]: ...
    async def franchise_entries(self, ctx: Ctx, key: str) -> list[Entry]: ...  # existing Entry
```

It runs like `entries()` (ADR 0016): read-only session, the same deadline and error rules (`run_call` in `core/plugin_routes.py`). The core adds `GET /api/franchises` (merged list, by name) and `GET /api/franchises/{key}` (each plugin's entries, grouped by plugin). The shell adds one page, `/franchises/$key`, which lists the entries under each app's name and links each group to that app's page with `?franchise=<name>`, which the plugin pages read to filter. `web/shell/src/plugin.ts` does not change. The MCP server gains a core tool `get_franchise` beside `get_entries`.

**Offline:** the franchise page needs a connection, like the Spend page. Each app's own franchise filter works offline from its copy.

## 4. Moving the data without losing any

### 4.1 Before the deploy

1. Every device sends its queue: the Sync screen says "Everything is on the server." (Tony, on the phone and the desktop). This is the main safety net; 4.3 handles what slips past it.
2. A backup snapshot is taken (`docs/OPERATIONS.md`, "Backups"). The migration is reversible, but the snapshot is the real undo.

### 4.2 The migration (one new revision; released ones are never edited, ADR 0008)

In one transaction:
- Create `collection_items` (the same columns as `library_items`), `collection_photos`, `collection_collections`, `collection_item_collections` and a new FTS5 table `collection_items_fts` (hand-written, AGENTS.md).
- Copy every `library_items` row whose `kind` is `figure` or `goods`, **soft-deleted rows included**, with the **same id** and every column as stored (`attrs` exactly as stored, `created_at`, `updated_at`, `received_at`, `deleted_at`).
- Copy their `library_photos` rows (same ids) to `collection_photos`. **Photo files are not touched:** they are content-addressed in `DATA_DIR/photos/`, flat, never deleted (ani-colle.md step 5), so both plugins can name the same file. The nightly backup already copies that folder (ADR 0021): nothing changes there.
- Copy the FTS text of the moved rows from `library_items_fts` (never re-derive it: the lookup fallback cannot be redone in SQL, ani-colle.md 4a), then delete those rows from it.
- Lists: see 4.4.
- Delete the moved rows from `library_items`, `library_photos` and `library_item_collections`.
- The downgrade copies everything back the same way. `test_collection_migration.py` runs upgrade, downgrade, upgrade over a database with every kind, status, a deleted row, photos, lists and preorder fields, and checks each row byte for byte.

Then `SCHEMA_HEAD` and `make release-migrations`, as usual.

### 4.3 Writes in flight

Three kinds of write can arrive after the move from a device that still has the old app, or old queued bodies:

| What | Old behaviour after the move | Fix |
|---|---|---|
| A queued item write `plugin: library, kind: items` with a figure or goods body | Library would re-create the figure as a Library row | **Library refuses** `kind` figure or goods (422 online; `refused` on sync) with "Figures and goods moved to Collection. Reload the app and this change is sent there." A refused entry stays on the device until it is sent or discarded (ADR 0017), so nothing is lost. |
| The same entry, once the new app is loaded | | **The new app re-homes it once:** an IndexedDB upgrade (database version 3, in `api-client/src/offline.ts`) rewrites every queue entry with `plugin: library` and a figure or goods body to `plugin: collection` and sets refused ones back to waiting. It runs inside the upgrade, before any send. |
| A waiting photo (`files` store) of a moved item | Its upload to `/api/library/items/{id}/photos` is 404 and it is marked refused, kept | The same upgrade re-homes file entries whose parent is a re-homed queue entry or a figure or goods row in the old Library copy, and clears their refusal. |
| A `PUT /api/library/items/{id}` from an old open page | Refused as above | Reload. |

The ids are the same, so the re-homed write lands on the moved row and last-write-wins (`updated_at`) works as before. The Library's offline copy `library/items` still holds figures: the upgrade deletes it, and the next `pullOffline` fetches books only; Collection pulls `collection/items` fresh.

`library_check_owned` with a `jan` or a figure kind answers with a `ToolInputError`: "Figures and goods moved to Collection: call collection_check_owned." It is removed one release later.

### 4.4 Lists (`library_collections`)

A list is a set of item ids. After the move a list may hold books, figures or both. **Recommendation:** a list with only books stays in Library; a list with only figures and goods moves to Collection (same id); a list with both is copied to both, each keeping its own items. Deleted lists go where their items were, or to Library if empty. A queued `collections` write is applied by Library as before; if that list now also lives in Collection, the change is not mirrored there (rare; noted in the release note).

## 5. What else changes

- **"Do I own this?" across apps.** Each app answers for its own rows, online and offline from its own copy; the shared fixtures `check_owned.json` split into a book file and a figure file. The scanner keeps its prefix rule: in Library a 45 or 49 JAN says "This is a figure or goods barcode" with a button to ask Collection, and in Collection a 978/979 ISBN says the same towards Library. The button opens the other app's check sheet with the code filled in (a link to `/apps/<id>?check=<code>`; plain URL, no import). On the phone home both quick actions appear: "Do I own this book?" and "Do I own this figure?" (question 5: or one combined action, which would need the contract to let the shell ask both copies).
- **Preorder reminders** move entirely: they only ever ran for figure and goods rows. Ids become `collection-arrival-<id>` and `collection-payment-<id>`; the contract has no dismiss, so the rename is invisible.
- **Home tile.** Library: Books owned, with wishlist, lent and on order in small print; the flat keys `owned`, `wishlist`, `lent` stay as they are (books only, already). Collection: Figures and Goods counts, then "N preorders to check" and "N payments due".
- **Spend pages.** Each app's Spend view and `GET /api/<id>/stats` cover its own rows. Library's `library_collection_stats` becomes `library_stats` (books only, without the kind breakdown); Collection gets `collection_stats` with kind, franchise and year. The old tool name answers one release with a pointer, then goes.
- **`entries()`** of each plugin lists its own rows; the facts lose `kind` in Library.
- **Export** stays `version: 1` in both; the shape is unchanged, only the rows split. An Ani Colle export from before the split still describes every row.
- **Finance** (the other design note, [finance.md](finance.md)) reads purchases from both apps through the same kind of optional hook.

## 6. Steps (one PR each, reviewed as before)

1. **These notes, and Tony's answers.** Done when: Tony has answered section 8; the contract ADR is written as `proposed` or `accepted` per his answer.
2. **Shared code moves to core and api-client** (section 2 table), Library still Ani Colle. Done when: every Library test passes unchanged and `test_architecture.py` is green; no behaviour changed.
3. **Collection plugin, empty, and the migration.** `make new-plugin id=collection name="Collection"`, the tables, the migration of section 4.2, Library refusing figure and goods writes, `SCHEMA_HEAD`, `make api-client`. Done when: the migration test round-trips every row and photo byte for byte; a figure body to Library is refused online and on sync; Library's book tests pass unchanged.
4. **Collection screens and offline.** The figure and goods code moves from Library (add, detail, photos, preorders, JAN check, spend, export), the offline copy, sync handlers, the IndexedDB version 3 re-homing. Done when: e2e: queue a figure edit and a photo offline on the old app build, deploy the split, load the new app, and both land in Collection exactly once; every ani-colle e2e passes against Collection.
5. **Library back to books.** Kind filter and figure code removed, name "Library", tile, `library_stats`, tool pointers. Done when: Library shows only books, and no `figure` or `goods` string is left in `api/lifeboard/plugins/library` or `web/plugins/library` except the refusal and its test.
6. **Franchises across apps** (if Tony approves the contract addition). `core/franchise.py`, the hook in both plugins, the core routes, the shell page, `get_franchise`, the `?franchise=` filter, "Rename everywhere". Done when: a franchise with two manga and one figure shows all three on one page; an anime-only franchise shows only Collection; a book with no franchise appears under its series; the MCP tool gives the same answer as the page.

## 7. Decisions (recommendations, taken unless Tony says otherwise)

1. **`library` stays the manga id;** the new plugin is `collection`. Renaming costs a migration of every table and queued body for nothing.
2. **Franchise is a name on each row,** compared by a shared key; no franchise table. It works offline for free.
3. **Move code, share through core and api-client,** never plugin to plugin.
4. **Same ids on the move,** so queued writes, photo links and last-write-wins keep working.
5. **Drain the queue first, then re-home what slipped through** in the app; Library refuses figures instead of quietly re-creating them.
6. **Photo files stay put;** only their rows move.

## 8. Questions for Tony

1. **Names on screen:** "Library" and "Collection"? Or keep "Ani Colle" for the figures app?
2. **Contract addition (needs your approval):** the optional `HasFranchises` hook, two core routes, a shell page and a core MCP tool `get_franchise` (section 3.2). Without it there is no cross-app franchise page; each app would only filter its own rows.
3. **Aliases:** should one franchise have several names (葬送のフリーレン = Frieren), or is renaming to one spelling enough?
4. **Books without a franchise:** count them under their series on the franchise page (recommended), and should there be a one-time "fill franchise from series" for manga?
5. **"Do I own this?" on the phone:** two quick actions (one per app, recommended), or one combined action that asks both apps (needs another contract change for the offline case)?
6. **Art books without an ISBN** are `goods` today and move to Collection. Should they go to Library instead?
7. **Mixed lists:** is copying a list that holds both books and figures into both apps fine (section 4.4)?
8. **Deploy day:** are you happy to empty the Sync screen on every device before the deploy (section 4.1)?
