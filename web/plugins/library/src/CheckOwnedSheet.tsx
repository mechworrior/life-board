import { type LibraryItemOut, NoCopyError } from "@lifeboard/api-client";
import { lazy, Suspense, useState } from "react";
import { type CheckOwnedParams, isInvalidInput, useCheckOwned } from "./api";
import {
  BAD_CHECK_DIGIT,
  BAD_JAN_CHECK_DIGIT,
  display,
  isBook,
  KIND_LABEL,
  KINDS,
  looksLikeIsbn,
  looksLikeJan,
  type NewKind,
  normalizeIsbn,
  normalizeJan,
  type ScannedCode,
  VERDICT_LABEL,
} from "./lib";
import {
  CopyNote,
  inputCls,
  itemTitle,
  primaryBtn,
  QuantityChip,
  StatusChip,
  secondaryBtn,
  seriesText,
} from "./ui";

const BarcodeScanner = lazy(() => import("./BarcodeScanner"));

const attrsOf = (item: LibraryItemOut) => item.attrs as Record<string, unknown>;

const charactersOf = (item: LibraryItemOut): string[] => {
  const names = attrsOf(item).characters;
  return Array.isArray(names)
    ? names.filter((c): c is string => typeof c === "string" && c !== "")
    : [];
};

const isBlind = (item: LibraryItemOut) => Boolean(attrsOf(item).blind);

const isSet = (item: LibraryItemOut) => {
  const pieces = attrsOf(item).set_of;
  return typeof pieces === "number" && pieces > 1;
};

// What tells one row from another in the answer: a book's series and edition, a figure's or
// goods item's franchise, characters, maker, edition and release (a re-release has the same JAN).
const detail = (item: LibraryItemOut) =>
  (isBook(item)
    ? [seriesText(item), display(item, "edition").value]
    : [
        item.franchise,
        charactersOf(item).join(", "),
        attrsOf(item).maker,
        item.edition,
        item.release,
      ]
  )
    .filter(Boolean)
    .join(" · ");

// Why a JAN answer is "maybe": the box holds different things, or both a set and single pieces.
function janReason(items: LibraryItemOut[]) {
  const held = items.filter((i) => i.status !== "wishlist");
  const blind = items.some((i) => Boolean(attrsOf(i).blind));
  const names = [
    ...new Set(held.flatMap(charactersOf).map((c) => c.normalize("NFKC"))),
  ];
  const lists = new Set(items.map((i) => charactersOf(i).sort().join("\n")));
  return {
    sameBox: blind || lists.size > 1,
    names,
    setAndSingle: held.some(isSet) && held.some((i) => !isSet(i)),
  };
}

export default function CheckOwnedSheet() {
  const [kind, setKind] = useState<NewKind>("book");
  const [maker, setMaker] = useState("");
  const [characters, setCharacters] = useState("");
  const [note, setNote] = useState("");
  const [text, setText] = useState("");
  const [params, setParams] = useState<CheckOwnedParams | null>(null);
  const [badIsbn, setBadIsbn] = useState(false);
  const [scanning, setScanning] = useState(false);
  const result = useCheckOwned(params);
  const [askedAt, setAskedAt] = useState(0);
  // The user's question is open. An answer also stays while it is asked again by itself.
  const checking = result.isFetching && result.dataUpdatedAt < askedAt;
  const maybe = result.data?.verdict === "maybe";
  const reason = janReason(result.data?.items ?? []);
  const sameBox = maybe && Boolean(params?.jan) && reason.sameBox;

  function submit(e: React.FormEvent) {
    e.preventDefault();
    check(text);
  }

  // An ISBN is a book, a 45/49 code is a JAN of a figure or goods item, any other asks.
  function scanned(code: string, hit?: ScannedCode) {
    setText(code);
    setNote("");
    if (!hit || hit.kind === "isbn") {
      setKind("book");
      check(code, "book");
    } else if (hit.kind === "jan") {
      const next = kind === "book" ? "figure" : kind;
      setKind(next);
      check(code, next);
    } else {
      setNote(
        `Barcode ${code}: is it a book, a figure or goods? Choose, then check.`,
      );
    }
  }

  function check(raw: string, as: NewKind = kind) {
    const value = raw.trim();
    if (!value) return;
    setBadIsbn(false);
    let next: CheckOwnedParams;
    if (as === "book") {
      const isbn = normalizeIsbn(value);
      if (!isbn && looksLikeIsbn(value)) {
        setBadIsbn(true);
        setParams(null);
        return;
      }
      next = isbn ? { isbn } : { title: value };
    } else {
      const jan = normalizeJan(value);
      if (!jan && looksLikeJan(value)) {
        setBadIsbn(true);
        setParams(null);
        return;
      }
      const names = characters
        .split(/[\n,、]/)
        .map((c) => c.trim())
        .filter(Boolean);
      next = jan
        ? { jan, kind: as }
        : {
            title: value,
            kind: as,
            ...(maker.trim() ? { maker: maker.trim() } : {}),
            ...(names.length ? { characters: names } : {}),
          };
    }
    setAskedAt(Date.now());
    // The same question has the same query key, so ask again by hand.
    if (JSON.stringify(params) === JSON.stringify(next)) void result.refetch();
    else setParams(next);
  }

  if (scanning) {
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

  return (
    <div className="space-y-3">
      <form className="space-y-3" onSubmit={submit}>
        <fieldset aria-label="Kind" className="flex gap-1">
          {KINDS.map((k) => (
            <button
              key={k}
              type="button"
              aria-pressed={kind === k}
              className={`${secondaryBtn} ${kind === k ? "bg-neutral-100 font-semibold" : ""}`}
              onClick={() => {
                setKind(k);
                setNote("");
              }}
            >
              {KIND_LABEL[k]}
            </button>
          ))}
        </fieldset>
        <label className="block space-y-1 text-sm">
          <span>{kind === "book" ? "ISBN or title" : "JAN or title"}</span>
          <input
            className={inputCls}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        {kind !== "book" && (
          <>
            <label className="block space-y-1 text-sm">
              <span>Maker (for a title)</span>
              <input
                className={inputCls}
                value={maker}
                onChange={(e) => setMaker(e.target.value)}
              />
            </label>
            <label className="block space-y-1 text-sm">
              <span>Characters (for a title, one per line)</span>
              <textarea
                className={inputCls}
                rows={2}
                value={characters}
                onChange={(e) => setCharacters(e.target.value)}
              />
            </label>
          </>
        )}
        <div className="flex gap-2">
          <button type="submit" className={primaryBtn}>
            Check
          </button>
          <button
            type="button"
            className={secondaryBtn}
            onClick={() => setScanning(true)}
          >
            Scan
          </button>
        </div>
      </form>
      {note && <p role="status">{note}</p>}
      {params && checking && <p>Checking...</p>}
      {badIsbn && (
        <p role="alert">
          {kind === "book" ? BAD_CHECK_DIGIT : BAD_JAN_CHECK_DIGIT}
        </p>
      )}
      {params && result.isError && (
        <p role="alert">
          {isInvalidInput(result.error)
            ? params.isbn
              ? BAD_CHECK_DIGIT
              : params.jan
                ? BAD_JAN_CHECK_DIGIT
                : "Enter a title, ISBN or JAN to check."
            : `Could not check your library.${
                result.error instanceof NoCopyError
                  ? " You are offline, and this device has no complete copy of it yet."
                  : ""
              }`}
        </p>
      )}
      {params && result.data && !checking && (
        <div className="space-y-2">
          <p role="status" className="text-lg font-semibold">
            {result.data.offline && result.data.verdict === "not_found"
              ? "Not in the copy on this device"
              : sameBox
                ? "Same box"
                : (VERDICT_LABEL[result.data.verdict] ?? result.data.verdict)}
          </p>
          <CopyNote offline={result.data.offline} />
          {sameBox && (
            <p className="text-sm">
              {reason.names.length > 0
                ? `You have: ${reason.names.join(", ")}.`
                : "It is a random package, so what you have is not certain."}
            </p>
          )}
          {maybe && reason.setAndSingle && !sameBox && (
            <p className="text-sm">
              This JAN is for a set and for single pieces; check which one you
              have.
            </p>
          )}
          {maybe && !params.jan && result.data.items.some(isBlind) && (
            <p className="text-sm">
              One of these is a random package, so the title can't say which one
              you have.
            </p>
          )}
          {maybe && !params.jan && result.data.items.some(isSet) && (
            <p className="text-sm">
              One of these is a set; the title can't say whether you mean the
              set or a single piece.
            </p>
          )}
          {result.data.verdict === "maybe" && (
            <p className="text-sm">
              {kind === "book"
                ? "Check whether yours is among these. For a series, add the volume to the title."
                : "Check whether yours is among these: a box can hold another character, a set or another edition."}
            </p>
          )}
          {result.data.lookup_unavailable &&
            result.data.verdict === "not_found" && (
              <p className="text-sm">
                This ISBN couldn't be looked up just now, so another edition you
                own may have been missed. Check again later, or try the title.
              </p>
            )}
          <ul className="divide-y text-sm">
            {result.data.items.map((item) => (
              <li
                key={item.id}
                className="flex items-center justify-between gap-2 py-2"
              >
                <span>
                  <span className="block">{itemTitle(item)}</span>
                  <span className="block text-xs text-neutral-500">
                    {detail(item)}
                  </span>
                </span>
                <span className="flex gap-1">
                  <QuantityChip item={item} />
                  <StatusChip
                    status={item.status}
                    prefix={maybe ? "This one:" : undefined}
                  />
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
