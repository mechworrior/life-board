# Finance: design notes

Tony's request (voice, 26 Dec 2026): a personal finance app that tracks spending across his credit cards and his spending habits by category. Statements come in as CSV files downloaded from each card issuer; Tony banks in Japan and no bank-linking service is used. Library and Collection spending should feed in. These notes are for Tony to approve; nothing is built. Facts about the code were checked on 26 Dec 2026 against `main` at `3e1fbef`.

**In short:** a new plugin `finance`. Tony uploads a card statement CSV on the desktop; the server decodes it (UTF-8 or Shift-JIS/CP932, standard library only), maps its columns through a saved **profile per issuer**, shows a preview with duplicates marked, and stores the rows on confirm. Each row gets a category from simple merchant rules, which Tony can override. A purchase is counted once, at its full amount on the day of use, whether it is paid in one go, in installments (分割) or by revolving (リボ); fees are their own category. Books, figures and goods from Library and Collection are **linked** to the card row that paid for them, never added on top of it. Budgets per month and category give a "over budget" attention item. Import needs a connection. Only a card's last four digits are stored, and only if Tony types them. No new dependency; one small optional contract addition is shared with [the collection split](collection-split.md).

## 1. What other apps do

| Project | Idea worth taking | What to avoid |
|---|---|---|
| [Firefly III data importer](https://docs.firefly-iii.org/references/data-importer/roles/) | A **role per column** (date, description, amount, ignore...), saved as a [JSON import configuration](https://docs.firefly-iii.org/references/data-importer/json/) and reused; [duplicate detection](https://docs.firefly-iii.org/references/data-importer/duplicate-detection/) by a hash of the row's content when the file has no id ("classic"), or by an id column ("cell"); rules that set a category | A separate importer app and API token: too heavy for one user |
| [Actual Budget](https://actualbudget.org/docs/transactions/importing) | Uses the file's id when there is one; otherwise matches on date, amount and a similar payee, looking a few days back ([write-up](https://medium.com/actualbudget/how-transaction-reconciliation-works-8dc5749bbd21)) | Quiet fuzzy merging: issue [#2562](https://github.com/actualbudget/actual/issues/2562) merges rows that differ only by id; we show "looks similar" and let Tony decide |
| [GnuCash CSV import](https://code.gnucash.org/docs/C/gnucash-manual/trans-import.html) | Column types picked on a preview, saved as a named **preset**, loaded next time | Presets kept in a local state file and reported lost on a new machine ([list post](https://lists.gnucash.org/pipermail/gnucash-user/2026-February/119633.html)): ours live in the database, so they are backed up |
| [beancount-multitool](https://rlan.github.io/beancount-multitool) | Ready importers for Japanese institutions (楽天カード among them), and a merchant-to-account **mapping file** for categories | Command line only |

## 2. Japanese card statements (利用明細 CSV)

**What is known, with sources.** Issuers do not publish a column specification. What could be confirmed on 26 Dec 2026:

- **楽天カード:** confirmed statements download per billing month as CSV, from the PC version of 楽天e-NAVI only. The merchant column may be cut short and some characters may be garbled. A revolving purchase appears only when it is first used, without fee, count, this month's payment or balance; some items take two rows ([楽天カード, CSV形式のダウンロード](https://www.rakuten-card.co.jp/e-navi/p/rc/e-navi/statement/popup2.html)). The header row, as an open importer records it: `"利用日","利用店名・商品名","利用者","支払方法","利用金額","支払手数料","支払総額","10月支払金額","11月繰越残高","新規サイン"` ([beancount-multitool, 楽天カード](https://rlan.github.io/beancount-multitool/institutions/rakuten_card.html)). Two columns carry the **month in their name**, so headers change every month. Its source ([RakutenCard.py](https://github.com/rlan/beancount-multitool/blob/main/src/beancount_multitool/RakutenCard.py)) joins an ETC row with the row after it, and notes that refund rows show 0 in `支払総額`; it reads the file without naming an encoding, which suggests UTF-8 for this issuer (not confirmed).
- **三井住友カード (Vpass):** no official column list found. An npm package for its CSV says the file is Shift_JIS and that descriptions may contain commas ([vpass-csv-parser](https://www.npmjs.com/package/vpass-csv-parser), as quoted by a search result; the page refused a direct fetch). The member pages warn that the merchant name may be the mall or operator, and that online shops may use the shipping date as the day of use ([三井住友カード, ご利用明細](https://www.smbc-card.com/mem/oshiharai/meisai_about.jsp)).
- **Encodings in general:** Japanese accounting tools still ask for Shift-JIS when a CSV is opened in Excel ([freee](https://support.freee.co.jp/hc/ja/articles/115002727126), [マネーフォワード](https://biz.moneyforward.com/support/tax-return/faq/import-error/ie04.html)), and need the row where the data starts, since some files have lines above the header ([弥生会計](https://support.yayoi-kk.co.jp/subcontents.html?page_id=27075)).

**What we therefore assume:** each issuer's file differs; it may have summary lines above the header and total lines below the data; it may be CP932 or UTF-8 (with or without a byte order mark); a header may carry a month; a purchase may span two rows; amounts may have commas or the yen sign. The real layouts come from **Tony's own files**: one redacted sample per card becomes a test fixture (question 2).

### Column mapping: saved profiles

A **profile** says how to read one issuer's file. It is stored in `finance_profiles` and is plain data, so a new issuer needs no code:

| Field | Example (楽天カード) |
|---|---|
| `encoding` | `auto` (try UTF-8 strictly, then `cp932`; both are in Python's standard library), or fixed |
| `header_match` | the cells that identify the header row, as patterns: `利用日`, `利用店名・商品名`, `\d+月支払金額` |
| `skip_until_header`, `stop_at` | lines above the header are skipped; a row whose first cell matches a "total" pattern ends the data |
| `columns` | a role per column, found by header pattern, else by position: `use_date`, `merchant`, `user`, `payment_kind`, `amount`, `fee`, `installments`, `ignore` |
| `date_format` | `YYYY/MM/DD`, `YY/MM/DD`, `MM/DD` with the year from the statement month |
| `payment_kinds` | text to kind: `1回払い` → one-off, `分割` → installment, `リボ` → revolving, `ボーナス` → bonus, `2回払い` → installment |
| `continuation` | a row with no date and no amount is joined to the row above (ETC, foreign currency lines) |

The first file from a new card opens the **mapping screen**: the first 20 rows as decoded, a role per column (as in Firefly III and GnuCash), the encoding with a "looks garbled? switch" button, and a live preview of the parsed rows. Saving makes the profile. A later file whose header matches a profile uses it straight away. A built-in profile for 楽天カード ships from the header above; the rest are made from Tony's files.

### Amounts, refunds, installments and revolving

- **Yen only**, whole numbers. `¥`, `円`, commas and full-width digits are accepted; anything else refuses the row with its line number (the import shows those rows; it never guesses).
- **A purchase counts once, at `利用金額`, on `利用日`,** whatever the payment kind. That is "spending habits": a ¥120,000 figure paid in 12 installments is ¥120,000 of Figures in the month it was bought. The statement's per-month amount (`当月支払金額`) is stored on the row for a "what will I pay this month" view, not used for spending.
- **Installment and revolving fees** (`支払手数料`, or a separate fee row) are a row of their own in the category **Fees**, so habits and the cost of credit stay apart.
- **Revolving rows** appear once (楽天カード shows them only on first use, see above). Later statements' interest rows, if a file has them, map to Fees by a rule.
- **Refunds** are negative rows in the same category as the purchase they undo (by rule, or by picking the purchase). A month's category total is the net. A row with `利用金額` negative or a profile rule ("取消", "返品") is a refund; we never infer it from a 0 in another column.

### Duplicates on re-import

Card CSVs have no row id. Each row gets a **fingerprint**: card, day of use, amount, normalised merchant (NFKC, spaces removed, case folded) and the occurrence number among identical rows in that file (two ¥150 coffees on one day are both kept). The fingerprint is unique per card in the table.

- Re-importing the same file: every row is "already here"; nothing is added. The whole file's SHA-256 is stored too, so the preview can say "This file was imported on 3 Jan" at once.
- A row with the same card, day and amount but a different merchant text (a provisional statement against the confirmed one, a name cut short): **"looks similar"**, shown side by side, unticked by default. Tony decides; nothing is merged quietly (the Actual Budget lesson above).
- Recommended practice: import **confirmed** statements (確定), one per billing month.

## 3. Categories and budgets

- **Categories:** a short fixed starting list (Food, Daily goods, Transport, Books, Figures, Goods, Games, Subscriptions, Travel, Health, Fees, Other), editable. Each row has one.
- **Rules:** ordered "merchant contains" patterns, then "merchant matches" (a regular expression), set a category on import, like beancount-multitool's mapping file and Firefly III's rules. Changing a row by hand offers "always for this merchant", which adds a rule. Rules never change rows Tony has set by hand.
- **Budgets:** per month, per category or in total. A budget is a row with `from_month` and yen, like Food's goals: a new budget never changes past months.
- **Which month:** a row belongs to the month of its day of use (habits). The page can switch to "by statement month" for what was billed (question 4).

## 4. Library and Collection purchases

**The rule against double counting:** the card row is the money; the item is the explanation. Finance's totals are made only of its own rows (card rows and manual rows). An item from Library or Collection is **linked** to the card row that paid for it, and the link sets the category (Books, Figures, Goods) and shows the item's title beside the merchant. It never adds yen.

**How Finance reads the items.** Plugins may not read each other. Options weighed:

| Option | Verdict |
|---|---|
| Finance's page calls `/api/library/items` and `/api/collection/items` through `@lifeboard/api-client` | Passes the import tests, breaks their intent (and plugins in separate repos later). Rejected. |
| The existing stats routes (`GET /api/library/stats`) | Totals by year and franchise only; nothing to match a card row against. Rejected. |
| `entries()` through a new core route | `Entry.data` is untyped and has no price or shop today. Rejected. |
| **Optional read-only hook `purchases()`** | Recommended; the same shape of addition as `HasFranchises` in the split notes, in the same ADR. |

```python
class Purchase(BaseModel):
    id: str            # the item's id, stable
    title: str
    day: date | None   # acquired, else ordered (a preorder deposit), else None
    yen: int           # price_paid, tax included; never null (unpriced rows are left out)
    shop: str | None
    category: str      # the plugin's suggestion: "Books", "Figures", "Goods"

@runtime_checkable
class HasPurchases(Protocol):
    async def purchases(self, ctx: Ctx, start: date, end: date) -> list[Purchase]: ...
```

The core adds `GET /api/purchases?start=&end=` (every plugin with the hook, run like `entries()`), which the Finance page calls, as plugins already call core routes such as `GET /api/plugins`. Finance stores only the links (`finance_links`: card row id, plugin id, item id, yen), so its `summary()` reads its own tables only.

**Matching.** On the "Link purchases" view: for each purchase not yet linked, card rows with the same amount, a day of use from 3 days before to 10 days after the purchase day (online shops use the shipping date, see section 2), and a similar shop name are suggested. Tony confirms with one tap. A preorder with a deposit and a final payment links to two card rows (`yen` is split by the link). A purchase paid in cash can be marked "Not on a card": that makes a **manual row** in Finance (with the link), so the cash appears in the totals once. An unlinked purchase adds nothing until Tony decides.

## 5. Screens, summary and the agent

- **Page (desktop first):** the month, with total against budget and a bar per category; the rows of the month with search and a category menu per row; Import; Link purchases; Cards and profiles; Categories, rules and budgets. On the phone the same page reads well but import is desktop-only (a file from the issuer's PC site).
- **Tile:** "This month ¥182,400 of ¥200,000", and the category furthest over budget.
- **Attention** (from the summary's `range`, never the wall clock, as in the authoring guide):
  - **Over budget:** `finance-over-<category>-<YYYY-MM>`, when a category's (or the total's) spending this month passes its budget; title "Figures: ¥34,000 over budget". It goes away next month or when the budget is raised.
  - **Statement to import:** `finance-import-<card>-<YYYY-MM>`, when a card's last imported statement is more than 40 days old (question 5: wanted?).
- **MCP tools** (read-only, typed, ADR 0014):
  - `finance_month`: totals by category for a month against budgets, with refunds netted and fees apart.
  - `finance_transactions`: rows by month, category, card or text, at most 100, newest first. No card numbers in the answer (cards by their name).
  - `entries()` lists rows, `timestamp` = when imported (edits leave it alone, ADR 0016), day of use in `data`.
- **Offline:** **import and every change need a connection**; the page says so offline, and there is no offline copy or queue (no `offlineWrites`, no sync handler). The tile shows whatever summary the home screen already has.

## 6. Tables (all `finance_`; `id` UUID, `created_at`, `updated_at`, `deleted_at` where it makes sense)

| Table | Fields |
|---|---|
| `finance_cards` | `name` ("楽天カード"), `issuer`, `last4` (optional, exactly 4 digits), `profile_id` |
| `finance_profiles` | `name`, `encoding`, `rules` (JSON, section 2), `builtin` |
| `finance_imports` | `card_id`, `file_name`, `file_sha256`, `statement_month`, counts (added, already here, similar, refused), `imported_at`. The file itself is **not kept** |
| `finance_transactions` | `card_id` (null for manual), `import_id`, `use_date`, `statement_month`, `merchant`, `merchant_key`, `yen` (negative for a refund), `payment_kind`, `installments`, `month_payment_yen`, `fee_yen`, `category_id`, `category_by_hand`, `note`, `fingerprint` (unique per card), `cells` (the row's cells as decoded, for re-parsing; see privacy) |
| `finance_categories` | `name`, `sort_order` |
| `finance_rules` | `pattern`, `match` (contains, regex), `category_id`, `sort_order` |
| `finance_budgets` | `category_id` (null = total), `from_month`, `yen` (null = none from here on) |
| `finance_links` | `transaction_id`, `plugin`, `item_id`, `yen` |

**Upload route:** `POST /api/finance/imports?card_id=` with the raw bytes as `application/octet-stream` (the API rules want a non-JSON type for binary), at most 2 MB, checked against `Content-Length` before reading like the photo route. It answers with the preview, kept as an import in state `preview`; `POST /api/finance/imports/{id}/commit` with the rows Tony ticked stores them. A preview not committed within a day is dropped. Every bad input is a 4xx; the CSV parser joins the no-5xx corpus (`api/tests/test_no_5xx.py`) with truncated, binary, mixed-encoding and huge-cell files.

## 7. Privacy and backups

- **Card numbers:** never stored in full. `last4` is typed by Tony and optional. Before a row's `cells` are saved, any run of 13 to 19 digits (spaces and hyphens allowed) that passes the Luhn check is replaced by `****` plus its last four; a masked number (`****-****-****-1234`) is reduced the same way. A test feeds a file with a full number in a header line and in a cell and checks that no 13-digit run reaches the database, the log or an answer.
- **The uploaded file is not kept** on disk; it is parsed in memory and dropped.
- **Logs:** an import logs counts only, never a merchant or amount (as MCP calls log argument names only).
- **Backups:** the rows are in the same SQLite file, so the nightly snapshot (ADR 0020) includes them with no change. That snapshot is **not encrypted** by Life-Board (ADR 0020, `docs/OPERATIONS.md`): whoever holds the bucket's keys can read Tony's spending. Question 6.

## 8. Steps (one PR each, reviewed as before)

1. **These notes, and Tony's answers;** one redacted statement per card as a fixture. Done when: section 10 is answered and the fixtures are in `api/tests/finance/fixtures/`.
2. **Plugin, tables, parser and profiles** (no UI). `make new-plugin id=finance name="Finance"`, migration, the decoder (UTF-8 then CP932), the profile reader, fingerprints, the card-number guard. Done when: every fixture parses to the expected rows (including a refund, an installment, a revolving row, an ETC two-row item and a month-named header); re-parsing the same file finds every row already here; a full card number never reaches the database.
3. **Import screens:** upload, mapping screen, preview with "already here" and "looks similar", commit, cards and profiles. Done when: e2e: import a fixture, re-import it (0 added), import the next month (only new rows added).
4. **Categories, rules, budgets, summary and tile.** Done when: summary tests at fixed times show "over budget" starting the day spending passes the budget and ending on the 1st of the next month; a hand-set category survives a rule change.
5. **Library and Collection purchases** (if Tony approves the hook). `purchases()` in both plugins, the core route, the Link view, manual rows for cash. Done when: a figure paid by card and linked counts once in the month; a manga marked "Not on a card" counts once; an unlinked purchase counts zero.
6. **Agent:** `finance_month`, `finance_transactions`, `entries()`. Done when: an MCP client asks "how much did I spend on figures in March?" and gets the same number as the page.

## 9. Decisions (recommendations, taken unless Tony says otherwise)

1. **CSV import only,** with saved profiles per issuer; no bank-linking service, no scraping of issuer sites.
2. **Standard library decoding** (UTF-8, then CP932); no encoding-detection package.
3. **A purchase counts once, in full, on its day of use;** installment and revolving fees are a separate category.
4. **Duplicates by fingerprint,** near-misses shown, never merged quietly.
5. **Items are linked to card rows, never added on top;** cash purchases become a manual row once.
6. **Online-only import and edits;** no offline queue for Finance.
7. **Last four digits at most,** typed by Tony; full numbers masked before anything is stored.

## 10. Questions for Tony

1. **Which cards** do you use (issuer and card name)? The design needs one statement CSV from each.
2. **Sample files:** can you download one confirmed statement per card and redact it (or let an agent mask names and amounts) so it becomes a test fixture?
3. **Contract addition (needs your approval):** the optional `HasPurchases` hook and `GET /api/purchases` (section 4), in the same ADR as the franchise hook. Without it, Library and Collection spending cannot feed Finance.
4. **Month:** spending by day of use (recommended), or by statement month?
5. **Reminders:** do you want "statement to import" after 40 days, or only "over budget"?
6. **Backups:** the nightly snapshot is not encrypted (ADR 0020). Is that acceptable with card spending in it, or should encrypting backups be decided again (that touches hosting and secrets, so it is yours)?
7. **Cash and e-money** (Suica, PayPay): only manual rows for now, or should their CSV exports be profiles too?
8. **Categories:** is the starting list right? Any you want split (for example Food into groceries and eating out)?
9. **Installments:** is "count the full price when bought" how you think about it, or do you want the monthly installment counted instead?
