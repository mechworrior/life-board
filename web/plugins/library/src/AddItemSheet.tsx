import type { LibraryItemIn } from "@lifeboard/api-client";
import { lazy, Suspense, useState } from "react";
import { AddCollectible } from "./AddCollectible";
import {
  dateProblem,
  isInvalidInput,
  useCheckOwned,
  useLookup,
  useSaveItem,
} from "./api";
import {
  BAD_CHECK_DIGIT,
  KIND_LABEL,
  KINDS,
  looksLikeIsbn,
  type NewKind,
  normalizeIsbn,
  orNull,
  parseCreators,
  type ScannedCode,
  STATUS_LABEL,
  STATUSES,
  type Status,
} from "./lib";
import { CopyNote, inputCls, primaryBtn, secondaryBtn } from "./ui";

const BarcodeScanner = lazy(() => import("./BarcodeScanner"));

const DUPLICATE_TEXT: Record<string, string> = {
  owned: "You already own this book.",
  different_edition: "You own a different edition of this book.",
  lent: "This book is lent out.",
  wishlist: "This book is on your wishlist.",
};

type Phase = "isbn" | "review" | "saved";

const EMPTY = {
  title: "",
  subtitle: "",
  series: "",
  series_index: "",
  edition: "",
  creators: "",
  location: "",
  notes: "",
  acquired_at: "",
};

// The first question of the sheet: what is being added.
function KindPicker({
  kind,
  onChange,
}: {
  kind: NewKind;
  onChange: (kind: NewKind) => void;
}) {
  return (
    <fieldset aria-label="Kind" className="flex gap-1">
      {KINDS.map((k) => (
        <button
          key={k}
          type="button"
          aria-pressed={kind === k}
          className={`${secondaryBtn} ${kind === k ? "bg-neutral-100 font-semibold" : ""}`}
          onClick={() => onChange(k)}
        >
          {KIND_LABEL[k]}
        </button>
      ))}
    </fieldset>
  );
}

// Adds a book (NDL lookup), a figure or a goods item. The kind comes first; a scan can also say
// it: an ISBN is a book, a 45/49 code is a JAN of a figure or goods item, and any other asks.
export default function AddItemSheet() {
  const [kind, setKind] = useState<NewKind>("book");
  const [carried, setCarried] = useState<{ code: string; isbn: boolean }>();
  const [asking, setAsking] = useState<ScannedCode | null>(null);
  const [round, setRound] = useState(0); // a new form for a new kind

  function choose(next: NewKind, code?: string) {
    setKind(next);
    setCarried(code ? { code, isbn: next === "book" } : undefined);
    setAsking(null);
    setRound((n) => n + 1);
  }

  const header = (
    <div className="space-y-1">
      <p className="text-sm">What are you adding?</p>
      <KindPicker kind={kind} onChange={(k) => choose(k)} />
    </div>
  );

  if (asking)
    return (
      <div className="space-y-3">
        <p className="text-sm">
          Barcode {asking.code}.{" "}
          {asking.kind === "jan"
            ? "A JAN: is it a figure or goods?"
            : "What is it?"}
        </p>
        <div className="flex gap-2">
          {KINDS.filter((k) => asking.kind !== "jan" || k !== "book").map(
            (k) => (
              <button
                key={k}
                type="button"
                className={secondaryBtn}
                onClick={() => choose(k, asking.code)}
              >
                {KIND_LABEL[k]}
              </button>
            ),
          )}
        </div>
      </div>
    );

  if (kind === "book")
    return (
      <AddBook
        key={round}
        header={header}
        initialIsbn={carried?.isbn ? carried.code : undefined}
        onOther={setAsking}
      />
    );
  return (
    <AddCollectible
      key={round}
      kind={kind}
      header={header}
      initialJan={carried?.code}
      onBook={(isbn) => choose("book", isbn)}
    />
  );
}

function AddBook({
  header,
  initialIsbn,
  onOther,
}: {
  header: React.ReactNode;
  initialIsbn?: string;
  onOther: (scanned: ScannedCode) => void;
}) {
  // One id per form: a retry after a lost response updates the same item.
  const [id, setId] = useState(() => crypto.randomUUID());
  const [phase, setPhase] = useState<Phase>(initialIsbn ? "review" : "isbn");
  const [raw, setRaw] = useState("");
  const [scanning, setScanning] = useState(false);
  const [isbnError, setIsbnError] = useState("");
  const [isbn, setIsbn] = useState<string | null>(initialIsbn ?? null);
  const [form, setForm] = useState(EMPTY);
  const [status, setStatus] = useState<Status>("owned");
  const [error, setError] = useState("");
  const [saved, setSaved] = useState({ title: "", queued: false });
  const lookup = useLookup(isbn);
  const owned = useCheckOwned(isbn ? { isbn } : null);
  const save = useSaveItem();

  // Only the first answer: a refetch after an error must not take the form away.
  const checking =
    isbn !== null &&
    [lookup, owned].some((q) => q.isPending && !q.isFetchedAfterMount);
  const rejected = isInvalidInput(lookup.error) || isInvalidInput(owned.error);
  const lookupStatus = lookup.isError ? "unavailable" : lookup.data?.status;
  const hints = lookup.data?.fields;
  const verdict = owned.data?.verdict;

  function lookUp(value: string) {
    const n = normalizeIsbn(value);
    if (n === null) {
      setIsbnError(
        looksLikeIsbn(value) ? BAD_CHECK_DIGIT : "Enter a 10 or 13 digit ISBN.",
      );
      return;
    }
    setIsbnError("");
    setIsbn(n);
    setPhase("review");
  }

  function submitIsbn(e: React.FormEvent) {
    e.preventDefault();
    lookUp(raw);
  }

  function scanned(value: string, hit?: ScannedCode) {
    if (hit && hit.kind !== "isbn") {
      onOther(hit);
      return;
    }
    setRaw(value);
    lookUp(value);
  }

  function skipIsbn() {
    setIsbn(null);
    setIsbnError("");
    setPhase("review");
  }

  function reset() {
    setId(crypto.randomUUID());
    setPhase("isbn");
    setRaw("");
    setIsbn(null);
    setForm(EMPTY);
    setStatus("owned");
    setError("");
  }

  function submitReview(e: React.FormEvent) {
    e.preventDefault();
    if (!form.title.trim() && !hints?.title) {
      setError("Enter a title.");
      return;
    }
    setError("");
    const now = new Date().toISOString();
    const body: LibraryItemIn = {
      kind: "book",
      status,
      // only what the user typed; lookup values stay out of my fields
      title: orNull(form.title),
      subtitle: orNull(form.subtitle),
      series: orNull(form.series),
      series_index: orNull(form.series_index),
      edition: orNull(form.edition),
      creators: parseCreators(form.creators),
      isbn13: lookup.data?.isbn13 ?? isbn,
      quantity: 1,
      attrs: {},
      location: orNull(form.location),
      notes: orNull(form.notes),
      acquired_at: orNull(form.acquired_at),
      collection_ids: [],
      created_at: now,
      updated_at: now,
    };
    const title = body.title ?? hints?.title ?? "";
    save.mutate(
      { id, body, label: title },
      {
        onSuccess: (result) => {
          setSaved({ title, queued: "queued" in result });
          setPhase("saved");
        },
      },
    );
  }

  if (phase === "saved") {
    return (
      <div className="space-y-3">
        <p role="status" className="text-base">
          {saved.queued ? "Saved on this device" : "Saved"}: {saved.title}
        </p>
        {saved.queued && (
          <p className="text-sm">
            The server can't be reached. It will be sent when there is a
            connection.
          </p>
        )}
        <button type="button" className={primaryBtn} onClick={reset}>
          Add another
        </button>
      </div>
    );
  }

  if (phase === "isbn" && scanning) {
    return (
      <Suspense fallback={<p>Loading scanner...</p>}>
        <BarcodeScanner
          any
          onDetected={scanned}
          onClose={() => setScanning(false)}
        />
      </Suspense>
    );
  }

  if (phase === "isbn") {
    return (
      <form className="space-y-3" onSubmit={submitIsbn}>
        {header}
        <label className="block space-y-1 text-sm">
          <span>ISBN</span>
          <input
            className={inputCls}
            inputMode="numeric"
            value={raw}
            onChange={(e) => setRaw(e.target.value)}
          />
        </label>
        {isbnError && (
          <p role="alert" className="text-sm text-red-700">
            {isbnError}
          </p>
        )}
        <div className="flex items-center gap-4">
          <button type="submit" className={primaryBtn}>
            Look up
          </button>
          <button
            type="button"
            className={secondaryBtn}
            onClick={() => setScanning(true)}
          >
            Scan
          </button>
          <button
            type="button"
            className="text-sm underline"
            onClick={skipIsbn}
          >
            No ISBN
          </button>
        </div>
      </form>
    );
  }

  if (checking) return <p>Looking up...</p>;

  const field = (name: keyof typeof EMPTY, label: string, hint?: string) => (
    <label htmlFor={`add-${name}`} className="block space-y-1 text-sm">
      <span>{label}</span>
      {name === "creators" ? (
        <textarea
          id={`add-${name}`}
          className={inputCls}
          rows={3}
          value={form[name]}
          placeholder={hint ?? ""}
          onChange={(e) => setForm({ ...form, [name]: e.target.value })}
        />
      ) : (
        <input
          id={`add-${name}`}
          className={inputCls}
          value={form[name]}
          placeholder={hint ?? ""}
          onChange={(e) => setForm({ ...form, [name]: e.target.value })}
        />
      )}
    </label>
  );

  return (
    <form className="space-y-3" onSubmit={submitReview}>
      {verdict && verdict !== "not_found" && (
        <p
          role="alert"
          className="rounded-md border border-amber-500 p-2 text-sm"
        >
          {DUPLICATE_TEXT[verdict]}
        </p>
      )}
      <CopyNote offline={owned.data?.offline} />
      {rejected && (
        <p role="alert" className="text-sm text-red-700">
          {BAD_CHECK_DIGIT}
        </p>
      )}
      {owned.isError && !rejected && (
        <p role="alert" className="text-sm">
          Couldn't check for duplicates.
        </p>
      )}
      {isbn && lookupStatus === "not_found" && (
        <p className="text-sm">
          Not found, fill in by hand. NDL has no record of this ISBN.
        </p>
      )}
      {isbn && lookupStatus === "unavailable" && !rejected && (
        <p className="text-sm">
          NDL lookup is unavailable right now. Enter the details manually; they
          can be filled in later.
        </p>
      )}
      {isbn && <p className="text-xs text-neutral-500">ISBN {isbn}</p>}
      {field("title", "Title", hints?.title ?? undefined)}
      {field("subtitle", "Subtitle", hints?.subtitle ?? undefined)}
      {field("series", "Series", hints?.series ?? undefined)}
      {field("series_index", "Volume", hints?.series_index ?? undefined)}
      {field("edition", "Edition", hints?.edition ?? undefined)}
      {field(
        "creators",
        "Creators",
        hints?.creators.map((c) => c.name).join("\n") || undefined,
      )}
      <label className="block space-y-1 text-sm">
        <span>Status</span>
        <select
          className={inputCls}
          value={status}
          onChange={(e) => setStatus(e.target.value as Status)}
        >
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {STATUS_LABEL[s]}
            </option>
          ))}
        </select>
      </label>
      {field("location", "Location")}
      {field("notes", "Notes")}
      <label className="block space-y-1 text-sm">
        <span>Acquired</span>
        <input
          type="date"
          className={inputCls}
          value={form.acquired_at}
          onChange={(e) => setForm({ ...form, acquired_at: e.target.value })}
        />
      </label>
      {error && (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      )}
      {save.isError && (
        <p role="alert" className="text-sm text-red-700">
          Could not save. Try again.
          {dateProblem(save.error) && ` ${dateProblem(save.error)}`}
        </p>
      )}
      <div className="flex gap-2">
        <button type="submit" className={primaryBtn} disabled={save.isPending}>
          Save
        </button>
        <button
          type="button"
          className={secondaryBtn}
          disabled={save.isPending}
          onClick={reset}
        >
          Start over
        </button>
      </div>
    </form>
  );
}
