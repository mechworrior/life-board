import { NoCopyError } from "@lifeboard/api-client";
import { lazy, Suspense, useState } from "react";
import { type CheckOwnedParams, isInvalidInput, useCheckOwned } from "./api";
import {
  BAD_CHECK_DIGIT,
  display,
  looksLikeIsbn,
  normalizeIsbn,
  VERDICT_LABEL,
} from "./lib";
import {
  CopyNote,
  inputCls,
  itemTitle,
  primaryBtn,
  StatusChip,
  secondaryBtn,
  seriesText,
} from "./ui";

const BarcodeScanner = lazy(() => import("./BarcodeScanner"));

export default function CheckOwnedSheet() {
  const [text, setText] = useState("");
  const [params, setParams] = useState<CheckOwnedParams | null>(null);
  const [badIsbn, setBadIsbn] = useState(false);
  const [scanning, setScanning] = useState(false);
  const result = useCheckOwned(params);
  const [askedAt, setAskedAt] = useState(0);
  // The user's question is open. An answer also stays while it is asked again by itself.
  const checking = result.isFetching && result.dataUpdatedAt < askedAt;

  function submit(e: React.FormEvent) {
    e.preventDefault();
    check(text);
  }

  function scanned(isbn: string) {
    setText(isbn);
    check(isbn);
  }

  function check(raw: string) {
    const value = raw.trim();
    if (!value) return;
    const isbn = normalizeIsbn(value);
    setBadIsbn(!isbn && looksLikeIsbn(value));
    if (!isbn && looksLikeIsbn(value)) {
      setParams(null);
      return;
    }
    setAskedAt(Date.now());
    const next = isbn ? { isbn } : { title: value };
    // The same question has the same query key, so ask again by hand.
    if (params?.isbn === next.isbn && params?.title === next.title)
      void result.refetch();
    else setParams(next);
  }

  if (scanning) {
    return (
      <Suspense fallback={<p>Loading scanner...</p>}>
        <BarcodeScanner
          onDetected={scanned}
          onClose={() => setScanning(false)}
        />
      </Suspense>
    );
  }

  return (
    <div className="space-y-3">
      <form className="space-y-3" onSubmit={submit}>
        <label className="block space-y-1 text-sm">
          <span>ISBN or title</span>
          <input
            className={inputCls}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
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
      {params && checking && <p>Checking...</p>}
      {badIsbn && <p role="alert">{BAD_CHECK_DIGIT}</p>}
      {params && result.isError && (
        <p role="alert">
          {isInvalidInput(result.error)
            ? params.isbn
              ? BAD_CHECK_DIGIT
              : "Enter a title or ISBN to check."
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
              : (VERDICT_LABEL[result.data.verdict] ?? result.data.verdict)}
          </p>
          <CopyNote offline={result.data.offline} />
          {result.data.verdict === "maybe" && (
            <p className="text-sm">
              Check whether yours is among these. For a series, add the volume
              to the title.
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
                    {[seriesText(item), display(item, "edition").value]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                </span>
                <StatusChip status={item.status} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
